from __future__ import annotations

from datetime import timedelta, timezone

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import CloudSettings
from ..deps import get_current_user, get_db, get_settings
from ..models import CloudJobHold, User, WalletTransaction
from ..schemas import (
    ReleaseJobRequest,
    ReleaseJobResponse,
    ReserveJobRequest,
    ReserveJobResponse,
    SettleJobRequest,
    SettleJobResponse,
    SubmitJobRequest,
    SubmitJobResponse,
)
from ..services.providers import MediaAsrProvider
from ..services.wallet_ops import (
    compute_job_cost_cents,
    expire_promo_if_needed,
    lock_wallet_for_update,
    reap_expired_holds,
    utcnow,
    wallet_snapshot,
)

router = APIRouter(prefix="/api/cloud-jobs", tags=["cloud-jobs"])


@router.post("/reserve", response_model=ReserveJobResponse)
def reserve_cloud_job(
    req: ReserveJobRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: CloudSettings = Depends(get_settings),
):
    if settings.cloud_transcription == "off":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "CLOUD_TRANSCRIPTION_UNAVAILABLE",
                    "message": "Cloud Fast-Lane transcription is not available yet. Use the on-device engine ($0.00)."},
        )
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "Idempotency-Key header is required."},
        )

    if current_user.trust_level == "unverified":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "STAGE_1_VERIFICATION_REQUIRED",
                "message": "Verify your email and mobile number to use Cloud Fast-Lane credits.",
            },
        )

    scoped_key = f"reserve:{current_user.id}:{idempotency_key.strip()}"
    existing_tx = db.execute(
        select(WalletTransaction).where(WalletTransaction.idempotency_key == scoped_key)
    ).scalar_one_or_none()
    if existing_tx is not None:
        hold = db.get(CloudJobHold, existing_tx.reference_id)
        wallet = lock_wallet_for_update(db, current_user.id)
        if hold is not None:
            return ReserveJobResponse(
                job_token=hold.job_token,
                reserved_cents=hold.reserved_cents,
                expires_at=hold.expires_at,
                status=hold.status,
                wallet=wallet_snapshot(wallet),
            )

    # Clear stale holds first so expired jobs never block concurrency
    reap_expired_holds(db, settings)

    active_holds = db.execute(
        select(CloudJobHold).where(
            CloudJobHold.user_id == current_user.id,
            CloudJobHold.status.in_(["reserved", "processing"]),
        )
    ).scalars().all()

    if current_user.trust_level == "stage_1_email_phone":
        if req.estimated_duration_s > settings.stage_1_max_duration_seconds:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "STAGE_1_DURATION_LIMIT",
                    "message": "Stage 1 accounts are limited to 2 hours per file. Verify a card to unlock unlimited lengths.",
                },
            )
        if len(active_holds) >= settings.stage_1_max_concurrent_jobs:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "STAGE_1_CONCURRENCY_LIMIT",
                    "message": "Stage 1 accounts can run 1 active Cloud job at a time. Verify a card for multi-job concurrency.",
                },
            )
    else:
        if len(active_holds) >= settings.stage_2_max_concurrent_jobs:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "CONCURRENCY_LIMIT_REACHED",
                    "message": "Maximum concurrent Cloud Fast-Lane jobs reached. Wait for one to finish.",
                },
            )

    wallet = lock_wallet_for_update(db, current_user.id)
    expire_promo_if_needed(db, wallet)

    required_cents = compute_job_cost_cents(req.estimated_duration_s, req.rush, settings)
    available_cents = (wallet.promo_cents + wallet.paid_cents) - wallet.held_cents
    if available_cents < required_cents:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail={
                "code": "INSUFFICIENT_FUNDS",
                "message": (
                    f"Requires ${(required_cents / 100):.2f} available cloud credit "
                    f"(${(available_cents / 100):.2f} available)."
                ),
            },
        )

    expires_at = utcnow() + timedelta(minutes=settings.hold_ttl_minutes)
    hold = CloudJobHold(
        user_id=current_user.id,
        estimated_duration_s=req.estimated_duration_s,
        rush=req.rush,
        reserved_cents=required_cents,
        status="reserved",
        expires_at=expires_at,
    )
    db.add(hold)
    db.flush()

    wallet.held_cents += required_cents
    wallet.updated_at = utcnow()
    db.add(
        WalletTransaction(
            user_id=current_user.id,
            amount_cents=0,
            promo_delta_cents=0,
            paid_delta_cents=0,
            type="hold",
            idempotency_key=scoped_key,
            reference_id=hold.job_token,
            reason_code="CLOUD_JOB_RESERVE",
        )
    )
    db.commit()
    db.refresh(wallet)
    return ReserveJobResponse(
        job_token=hold.job_token,
        reserved_cents=hold.reserved_cents,
        expires_at=hold.expires_at,
        status=hold.status,
        wallet=wallet_snapshot(wallet),
    )


@router.post("/submit", response_model=SubmitJobResponse)
def submit_cloud_job(
    req: SubmitJobRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: CloudSettings = Depends(get_settings),
):
    if settings.cloud_transcription == "off":
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "CLOUD_TRANSCRIPTION_UNAVAILABLE",
                    "message": "Cloud Fast-Lane transcription is not available yet. Use the on-device engine ($0.00)."},
        )
    hold = db.execute(
        select(CloudJobHold).where(
            CloudJobHold.job_token == req.job_token,
            CloudJobHold.user_id == current_user.id,
        )
    ).scalar_one_or_none()
    if hold is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "HOLD_NOT_FOUND", "message": "Cloud job reservation token not found."},
        )
    expires_at = hold.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if hold.status != "reserved" or expires_at < utcnow():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "HOLD_NOT_ACTIVE", "message": "Reservation expired or already submitted."},
        )

    media_provider: MediaAsrProvider = request.app.state.media_asr_provider
    if req.media_path:
        measured_duration_s = media_provider.measure_media_duration_seconds(req.media_path)
    elif req.measured_duration_s is not None:
        measured_duration_s = req.measured_duration_s
    else:
        measured_duration_s = hold.estimated_duration_s

    effective_rush = hold.rush if req.rush is None else req.rush
    wallet = lock_wallet_for_update(db, current_user.id)
    expire_promo_if_needed(db, wallet)

    measured_cost = compute_job_cost_cents(measured_duration_s, effective_rush, settings)
    if measured_duration_s > hold.estimated_duration_s * 1.05 and measured_cost > hold.reserved_cents:
        additional_needed = measured_cost - hold.reserved_cents
        available = (wallet.promo_cents + wallet.paid_cents) - wallet.held_cents
        if available < additional_needed:
            # Release initial hold cleanly and abort
            release_amt = min(hold.reserved_cents, wallet.held_cents)
            wallet.held_cents = max(0, wallet.held_cents - release_amt)
            wallet.updated_at = utcnow()
            hold.measured_duration_s = measured_duration_s
            hold.status = "released"
            hold.updated_at = utcnow()
            db.add(
                WalletTransaction(
                    user_id=current_user.id,
                    amount_cents=0,
                    promo_delta_cents=0,
                    paid_delta_cents=0,
                    type="release",
                    idempotency_key=f"submit-abort:{hold.job_token}",
                    reference_id=hold.job_token,
                    reason_code="DURATION_MISMATCH_ABORT",
                )
            )
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail={
                    "code": "DURATION_TAMPER_INSUFFICIENT_FUNDS",
                    "message": (
                        f"Server measured {measured_duration_s}s audio (estimated {hold.estimated_duration_s}s) "
                        "and available credits cannot cover the additional hold."
                    ),
                },
            )
        wallet.held_cents += additional_needed
        hold.reserved_cents = measured_cost

    if (
        current_user.trust_level == "stage_1_email_phone"
        and measured_duration_s > settings.stage_1_max_duration_seconds
    ):
        release_amt = min(hold.reserved_cents, wallet.held_cents)
        wallet.held_cents = max(0, wallet.held_cents - release_amt)
        wallet.updated_at = utcnow()
        hold.measured_duration_s = measured_duration_s
        hold.status = "released"
        hold.updated_at = utcnow()
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "STAGE_1_DURATION_LIMIT",
                "message": "Measured media exceeds the 2-hour Stage 1 limit. Verify a card to process longer files.",
            },
        )

    hold.measured_duration_s = measured_duration_s
    hold.rush = effective_rush
    hold.status = "processing"
    hold.updated_at = utcnow()
    wallet.updated_at = utcnow()

    dispatch = media_provider.dispatch_to_asr(
        job_token=hold.job_token,
        duration_s=measured_duration_s,
        rush=effective_rush,
        settings=settings,
    )
    db.commit()
    db.refresh(wallet)
    return SubmitJobResponse(
        job_token=hold.job_token,
        status=hold.status,
        measured_duration_s=measured_duration_s,
        reserved_cents=hold.reserved_cents,
        asr_job_id=dispatch.asr_job_id,
        transcript_preview=dispatch.transcript_preview,
        wallet=wallet_snapshot(wallet),
    )


@router.post("/settle", response_model=SettleJobResponse)
def settle_cloud_job(
    req: SettleJobRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: CloudSettings = Depends(get_settings),
):
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "IDEMPOTENCY_KEY_REQUIRED", "message": "Idempotency-Key header is required."},
        )

    hold = db.execute(
        select(CloudJobHold).where(
            CloudJobHold.job_token == req.job_token,
            CloudJobHold.user_id == current_user.id,
        )
    ).scalar_one_or_none()
    if hold is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "HOLD_NOT_FOUND", "message": "Cloud job hold not found."},
        )

    scoped_key = f"settle:{current_user.id}:{idempotency_key.strip()}"
    existing_tx = db.execute(
        select(WalletTransaction).where(WalletTransaction.idempotency_key == scoped_key)
    ).scalar_one_or_none()
    if existing_tx is not None or hold.status == "settled":
        wallet = lock_wallet_for_update(db, current_user.id)
        settled = hold.settled_cents or 0
        return SettleJobResponse(
            job_token=hold.job_token,
            status=hold.status,
            settled_cents=settled,
            promo_deducted_cents=abs(existing_tx.promo_delta_cents) if existing_tx else 0,
            paid_deducted_cents=abs(existing_tx.paid_delta_cents) if existing_tx else 0,
            released_surplus_cents=max(0, hold.reserved_cents - settled),
            wallet=wallet_snapshot(wallet),
        )

    if hold.status not in ("reserved", "processing"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "HOLD_CANNOT_SETTLE", "message": f"Cannot settle job hold in state '{hold.status}'."},
        )

    wallet = lock_wallet_for_update(db, current_user.id)
    expire_promo_if_needed(db, wallet)

    billable_duration = req.actual_duration_s or hold.measured_duration_s or hold.estimated_duration_s
    actual_cost = compute_job_cost_cents(billable_duration, hold.rush, settings)

    # First release the hold before deducting promo_cents -> paid_cents so CHK (held_cents <= balance_cents) stays invariant
    release_held = min(hold.reserved_cents, wallet.held_cents)
    wallet.held_cents = max(0, wallet.held_cents - release_held)

    total_balance = wallet.promo_cents + wallet.paid_cents
    available_after_other_holds = max(0, total_balance - wallet.held_cents)
    if available_after_other_holds < actual_cost:
        # Restore hold cleanly before failing
        wallet.held_cents += release_held
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail={"code": "INSUFFICIENT_FUNDS_ON_SETTLE", "message": "Balance insufficient to settle final duration."},
        )

    # Spend Promo Credits FIRST, then Paid Credits
    promo_deduct = min(wallet.promo_cents, actual_cost)
    paid_deduct = actual_cost - promo_deduct
    wallet.promo_cents -= promo_deduct
    wallet.paid_cents -= paid_deduct
    wallet.updated_at = utcnow()

    hold.settled_cents = actual_cost
    hold.status = "settled"
    hold.updated_at = utcnow()
    surplus = max(0, hold.reserved_cents - actual_cost)

    db.add(
        WalletTransaction(
            user_id=current_user.id,
            amount_cents=-actual_cost,
            promo_delta_cents=-promo_deduct,
            paid_delta_cents=-paid_deduct,
            type="settle",
            idempotency_key=scoped_key,
            reference_id=hold.job_token,
            reason_code="CLOUD_JOB_SETTLED",
        )
    )
    db.commit()
    db.refresh(wallet)
    return SettleJobResponse(
        job_token=hold.job_token,
        status=hold.status,
        settled_cents=actual_cost,
        promo_deducted_cents=promo_deduct,
        paid_deducted_cents=paid_deduct,
        released_surplus_cents=surplus,
        wallet=wallet_snapshot(wallet),
    )


@router.post("/release", response_model=ReleaseJobResponse)
def release_cloud_job(
    req: ReleaseJobRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    hold = db.execute(
        select(CloudJobHold).where(
            CloudJobHold.job_token == req.job_token,
            CloudJobHold.user_id == current_user.id,
        )
    ).scalar_one_or_none()
    if hold is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "HOLD_NOT_FOUND", "message": "Cloud job hold not found."},
        )
    if hold.status in ("released", "expired"):
        wallet = lock_wallet_for_update(db, current_user.id)
        return ReleaseJobResponse(
            job_token=hold.job_token,
            status=hold.status,
            released_cents=0,
            wallet=wallet_snapshot(wallet),
        )
    if hold.status == "settled":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "HOLD_ALREADY_SETTLED", "message": "Settled jobs cannot be released."},
        )

    wallet = lock_wallet_for_update(db, current_user.id)
    release_amt = min(hold.reserved_cents, wallet.held_cents)
    wallet.held_cents = max(0, wallet.held_cents - release_amt)
    wallet.updated_at = utcnow()
    hold.status = "released"
    hold.updated_at = utcnow()

    idem_key = f"release:{hold.job_token}"
    if db.execute(select(WalletTransaction).where(WalletTransaction.idempotency_key == idem_key)).scalar_one_or_none() is None:
        db.add(
            WalletTransaction(
                user_id=current_user.id,
                amount_cents=0,
                promo_delta_cents=0,
                paid_delta_cents=0,
                type="release",
                idempotency_key=idem_key,
                reference_id=hold.job_token,
                reason_code=req.reason_code or "HOLD_RELEASED",
            )
        )
    db.commit()
    db.refresh(wallet)
    return ReleaseJobResponse(
        job_token=hold.job_token,
        status=hold.status,
        released_cents=release_amt,
        wallet=wallet_snapshot(wallet),
    )
