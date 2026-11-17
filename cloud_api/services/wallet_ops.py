from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from ..config import CloudSettings
from ..models import CloudJobHold, WalletBalance, WalletTransaction
from ..schemas import WalletSnapshotOut


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def compute_job_cost_cents(duration_s: int, rush: bool, settings: CloudSettings) -> int:
    minutes = max(1, math.ceil(duration_s / 60))
    raw = minutes * settings.cloud_rate_cents_per_minute
    if rush:
        raw = int(round(raw * settings.rush_multiplier))
    return max(settings.min_job_charge_cents, raw)


def lock_wallet_for_update(db: Session, user_id: str) -> WalletBalance:
    stmt = select(WalletBalance).where(WalletBalance.user_id == user_id)
    bind = db.get_bind()
    if bind is not None and bind.dialect.name != "sqlite":
        stmt = stmt.with_for_update()
    wallet = db.execute(stmt).scalar_one_or_none()
    if wallet is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "WALLET_NOT_FOUND", "message": "Wallet ledger record not found."},
        )
    return wallet


def expire_promo_if_needed(db: Session, wallet: WalletBalance) -> None:
    if wallet.promo_cents > 0 and wallet.promo_expires_at is not None:
        expires_at = wallet.promo_expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= utcnow():
            expired = wallet.promo_cents
            wallet.promo_cents = 0
            wallet.updated_at = utcnow()
            # Keep held_cents valid under chk_held_lte_balance
            max_balance = wallet.paid_cents
            if wallet.held_cents > max_balance:
                wallet.held_cents = max_balance
            db.add(
                WalletTransaction(
                    user_id=wallet.user_id,
                    amount_cents=-expired,
                    promo_delta_cents=-expired,
                    paid_delta_cents=0,
                    type="release",
                    idempotency_key=f"promo-expiry:{wallet.user_id}:{int(expires_at.timestamp())}",
                    reference_id="promo_expiry",
                    reason_code="PROMO_EXPIRED",
                )
            )


def wallet_snapshot(wallet: WalletBalance) -> WalletSnapshotOut:
    total = wallet.promo_cents + wallet.paid_cents
    available = max(0, total - wallet.held_cents)
    return WalletSnapshotOut(
        promo_cents=wallet.promo_cents,
        promo_expires_at=wallet.promo_expires_at,
        paid_cents=wallet.paid_cents,
        balance_cents=total,
        held_cents=wallet.held_cents,
        available_cents=available,
    )


def reap_expired_holds(db: Session, settings: CloudSettings, now: datetime | None = None) -> int:
    """Release reserved holds past expires_at and processing holds older than STALE_PROCESSING_MINUTES."""
    current = now or utcnow()
    stale_cutoff = current - timedelta(minutes=settings.stale_processing_minutes)

    stmt = select(CloudJobHold).where(
        or_(
            and_(CloudJobHold.status == "reserved", CloudJobHold.expires_at < current),
            and_(CloudJobHold.status == "processing", CloudJobHold.created_at < stale_cutoff),
        )
    )
    expired_holds = db.execute(stmt).scalars().all()
    count = 0
    for hold in expired_holds:
        wallet = lock_wallet_for_update(db, hold.user_id)
        release_amt = min(hold.reserved_cents, wallet.held_cents)
        wallet.held_cents = max(0, wallet.held_cents - release_amt)
        wallet.updated_at = current
        hold.status = "expired"
        hold.updated_at = current
        idem_key = f"reap:{hold.job_token}"
        existing_tx = db.execute(
            select(WalletTransaction).where(WalletTransaction.idempotency_key == idem_key)
        ).scalar_one_or_none()
        if existing_tx is None:
            db.add(
                WalletTransaction(
                    user_id=hold.user_id,
                    amount_cents=0,
                    promo_delta_cents=0,
                    paid_delta_cents=0,
                    type="release",
                    idempotency_key=idem_key,
                    reference_id=hold.job_token,
                    reason_code="HOLD_EXPIRED_REAPER",
                )
            )
        count += 1
    if count:
        db.commit()
    return count
