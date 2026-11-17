from __future__ import annotations

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from ..config import CloudSettings
from ..deps import get_current_user, get_db, get_settings
from ..models import PaymentMethod, User, WalletTransaction
from ..schemas import TopUpRequest, WalletSnapshotOut, WalletTransactionOut
from ..services.providers import StripeProvider
from ..services.wallet_ops import expire_promo_if_needed, lock_wallet_for_update, utcnow, wallet_snapshot

router = APIRouter(prefix="/api/wallet", tags=["wallet"])


@router.get("/balance")
def get_balance(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    wallet = lock_wallet_for_update(db, current_user.id)
    expire_promo_if_needed(db, wallet)
    db.commit()
    pms = db.execute(
        select(PaymentMethod).where(PaymentMethod.user_id == current_user.id)
    ).scalars().all()
    snap = wallet_snapshot(wallet)
    return {
        **snap.model_dump(),
        "trust_level": current_user.trust_level,
        "referral_code": current_user.referral_code,
        "payment_methods": [
            {
                "id": pm.stripe_payment_method_id,
                "brand": pm.brand,
                "last4": pm.last4,
                "exp_month": pm.exp_month,
                "exp_year": pm.exp_year,
                "funding": pm.funding,
                "is_default": pm.is_default,
            }
            for pm in pms
        ],
    }


@router.get("/transactions", response_model=list[WalletTransactionOut])
def get_transactions(
    limit: int = 100,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    rows = db.execute(
        select(WalletTransaction)
        .where(WalletTransaction.user_id == current_user.id)
        .order_by(desc(WalletTransaction.created_at))
        .limit(max(1, min(limit, 500)))
    ).scalars().all()
    return [
        WalletTransactionOut(
            id=r.id,
            amount_cents=r.amount_cents,
            promo_delta_cents=r.promo_delta_cents,
            paid_delta_cents=r.paid_delta_cents,
            type=r.type,
            idempotency_key=r.idempotency_key,
            reference_id=r.reference_id,
            reason_code=r.reason_code,
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.post("/topup", response_model=WalletSnapshotOut)
def topup_wallet(
    req: TopUpRequest,
    request: Request,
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
    scoped_key = f"topup:{current_user.id}:{idempotency_key.strip()}"
    existing_tx = db.execute(
        select(WalletTransaction).where(WalletTransaction.idempotency_key == scoped_key)
    ).scalar_one_or_none()
    if existing_tx is not None:
        wallet = lock_wallet_for_update(db, current_user.id)
        return wallet_snapshot(wallet)

    pm = db.execute(
        select(PaymentMethod).where(
            PaymentMethod.user_id == current_user.id,
            PaymentMethod.stripe_payment_method_id == req.payment_method_id,
        )
    ).scalar_one_or_none()
    if pm is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "PAYMENT_METHOD_NOT_FOUND", "message": "Verified payment method not found on account."},
        )

    stripe: StripeProvider = request.app.state.stripe_provider
    charge = stripe.charge_topup(
        amount_cents=req.amount_cents,
        stripe_customer_id=current_user.stripe_customer_id or f"cus_dev_{current_user.id[:12]}",
        payment_method_id=pm.stripe_payment_method_id,
        idempotency_key=scoped_key,
        settings=settings,
    )

    wallet = lock_wallet_for_update(db, current_user.id)
    expire_promo_if_needed(db, wallet)
    wallet.paid_cents += req.amount_cents
    wallet.updated_at = utcnow()
    db.add(
        WalletTransaction(
            user_id=current_user.id,
            amount_cents=req.amount_cents,
            promo_delta_cents=0,
            paid_delta_cents=req.amount_cents,
            type="topup",
            idempotency_key=scoped_key,
            reference_id=charge.charge_id,
            reason_code="WALLET_TOPUP",
        )
    )
    db.commit()
    db.refresh(wallet)
    return wallet_snapshot(wallet)
