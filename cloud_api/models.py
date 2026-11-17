from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _new_uuid() -> str:
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    email_domain: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    email_canonical_hmac: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    phone_hmac: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    phone_carrier_type: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    phone_risk_flag: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    password_hash: Mapped[str] = mapped_column(Text, nullable=False)
    trust_level: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="unverified",
    )  # unverified | stage_1_email_phone | stage_2_card
    referral_code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True)
    referred_by_user_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    stripe_customer_id: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    risk_score: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    wallet: Mapped["WalletBalance"] = relationship(
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
    )


class PaymentMethod(Base):
    __tablename__ = "payment_methods"
    __table_args__ = (
        CheckConstraint("funding <> 'prepaid'", name="chk_non_prepaid_funding"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    stripe_payment_method_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    stripe_card_fingerprint: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    brand: Mapped[str] = mapped_column(String(32), nullable=False, default="")
    last4: Mapped[str] = mapped_column(String(4), nullable=False, default="")
    exp_month: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    exp_year: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    funding: Mapped[str] = mapped_column(String(24), nullable=False)  # credit | debit | unknown (prepaid blocked)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    device_hmac: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    promo_claimed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    first_seen_user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class TrialClaim(Base):
    __tablename__ = "trial_claims"
    __table_args__ = (
        CheckConstraint("stage IN (1, 2)", name="chk_trial_stage"),
        CheckConstraint("granted_cents >= 0", name="chk_trial_granted_nonneg"),
        UniqueConstraint("user_id", "stage", name="uq_trial_user_stage"),
        UniqueConstraint("phone_hmac", "stage", name="uq_trial_phone_stage"),
        UniqueConstraint("device_hmac", "stage", name="uq_trial_device_stage"),
        UniqueConstraint("card_fingerprint", "stage", name="uq_trial_card_stage"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    stage: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    email_canonical_hmac: Mapped[str] = mapped_column(String(64), nullable=False)
    phone_hmac: Mapped[str | None] = mapped_column(String(64), nullable=True)
    device_hmac: Mapped[str | None] = mapped_column(String(64), nullable=True)
    card_fingerprint: Mapped[str | None] = mapped_column(String(128), nullable=True)
    granted_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class WalletBalance(Base):
    __tablename__ = "wallet_balances"
    __table_args__ = (
        CheckConstraint("promo_cents >= 0", name="chk_promo_nonneg"),
        CheckConstraint("paid_cents >= 0", name="chk_paid_nonneg"),
        CheckConstraint("held_cents >= 0", name="chk_held_nonneg"),
        CheckConstraint("held_cents <= (promo_cents + paid_cents)", name="chk_held_lte_balance"),
    )

    user_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    promo_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    promo_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    balance_cents: Mapped[int] = mapped_column(
        Integer,
        Computed("promo_cents + paid_cents", persisted=True),
        nullable=False,
    )
    held_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)

    user: Mapped["User"] = relationship(back_populates="wallet")


class WalletTransaction(Base):
    __tablename__ = "wallet_transactions"
    __table_args__ = (
        Index("idx_wallet_tx_user_created", "user_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    promo_delta_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    paid_delta_cents: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    type: Mapped[str] = mapped_column(String(32), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    reference_id: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    reason_code: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)


class CloudJobHold(Base):
    __tablename__ = "cloud_job_holds"
    __table_args__ = (
        CheckConstraint("estimated_duration_s > 0", name="chk_hold_est_pos"),
        CheckConstraint("reserved_cents >= 0", name="chk_hold_res_nonneg"),
        Index("idx_cloud_job_holds_user_status", "user_id", "status"),
        Index("idx_cloud_job_holds_reaper", "status", "expires_at", "created_at"),
    )

    job_token: Mapped[str] = mapped_column(String(36), primary_key=True, default=_new_uuid)
    user_id: Mapped[str] = mapped_column(String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    estimated_duration_s: Mapped[int] = mapped_column(Integer, nullable=False)
    measured_duration_s: Mapped[int | None] = mapped_column(Integer, nullable=True)
    rush: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reserved_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    settled_cents: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="reserved")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=_utcnow)
