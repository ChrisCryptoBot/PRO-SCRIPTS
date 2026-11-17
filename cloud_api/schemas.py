from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field


TrustLevel = Literal["unverified", "stage_1_email_phone", "stage_2_card"]


class SignupRequest(BaseModel):
    display_name: str = Field(..., min_length=1, max_length=120)
    email: str = Field(..., min_length=5, max_length=254)
    password: str = Field(..., min_length=8, max_length=256)
    referral_code: Optional[str] = Field(default=None, max_length=32)
    device_fingerprint: Optional[str] = Field(default=None, max_length=256)


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=254)
    password: str = Field(..., min_length=1, max_length=256)
    device_fingerprint: Optional[str] = Field(default=None, max_length=256)


class AuthUserOut(BaseModel):
    id: str
    display_name: str
    email_domain: str
    trust_level: TrustLevel
    referral_code: str
    phone_carrier_type: str = ""
    phone_risk_flag: bool = False
    risk_score: int = 0


class WalletSnapshotOut(BaseModel):
    promo_cents: int
    promo_expires_at: Optional[datetime] = None
    paid_cents: int
    balance_cents: int
    held_cents: int
    available_cents: int


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: AuthUserOut
    wallet: WalletSnapshotOut
    device_promo_eligible: bool = True


class VerifyStage1Request(BaseModel):
    phone: str = Field(..., min_length=7, max_length=32)
    otp_code: str = Field(..., min_length=4, max_length=12)
    email_otp_code: Optional[str] = Field(default=None, max_length=12)
    device_fingerprint: Optional[str] = Field(default=None, max_length=256)


class VerifyStage1Response(BaseModel):
    trust_level: TrustLevel
    promo_granted: bool
    granted_cents: int
    promo_reason: str
    phone_carrier_type: str
    phone_risk_flag: bool
    wallet: WalletSnapshotOut


class SetupIntentResponse(BaseModel):
    client_secret: str
    stripe_customer_id: str
    mode: Literal["stripe", "dev_simulated"]


class VerifyCardRequest(BaseModel):
    payment_method_id: str = Field(..., min_length=3, max_length=128)
    device_fingerprint: Optional[str] = Field(default=None, max_length=256)
    # Dev fallback token hints (ignored when live Stripe key is configured)
    card_last4: Optional[str] = Field(default=None, min_length=4, max_length=4)
    card_brand: Optional[str] = Field(default=None, max_length=32)
    exp_month: Optional[int] = Field(default=None, ge=1, le=12)
    exp_year: Optional[int] = Field(default=None, ge=2025, le=2099)
    funding: Optional[str] = Field(default=None, max_length=24)
    card_fingerprint_override: Optional[str] = Field(default=None, max_length=128)


class VerifyCardResponse(BaseModel):
    trust_level: TrustLevel
    promo_granted: bool
    granted_cents: int
    promo_reason: str
    referral_payout_triggered: bool
    payment_method_id: str
    brand: str
    last4: str
    funding: str
    wallet: WalletSnapshotOut


class DeviceRegisterRequest(BaseModel):
    device_fingerprint: str = Field(..., min_length=8, max_length=256)


class DeviceRegisterResponse(BaseModel):
    device_hmac: str
    promo_claimed_on_device: bool
    promo_eligible_for_stage1: bool
    secondary_promo_eligible_with_card: bool


class WalletTransactionOut(BaseModel):
    id: str
    amount_cents: int
    promo_delta_cents: int
    paid_delta_cents: int
    type: str
    idempotency_key: str
    reference_id: str
    reason_code: str
    created_at: datetime


class TopUpRequest(BaseModel):
    amount_cents: int = Field(..., ge=1000, le=250000)
    payment_method_id: str = Field(..., min_length=3, max_length=128)


class ReserveJobRequest(BaseModel):
    estimated_duration_s: int = Field(..., gt=0, le=86400)
    rush: bool = False


class ReserveJobResponse(BaseModel):
    job_token: str
    reserved_cents: int
    expires_at: datetime
    status: str
    wallet: WalletSnapshotOut


class SubmitJobRequest(BaseModel):
    job_token: str = Field(..., min_length=8, max_length=64)
    media_path: Optional[str] = Field(default=None, max_length=512)
    measured_duration_s: Optional[int] = Field(default=None, ge=1, le=86400)
    rush: Optional[bool] = None


class SubmitJobResponse(BaseModel):
    job_token: str
    status: str
    measured_duration_s: int
    reserved_cents: int
    asr_job_id: str
    transcript_preview: str = ""
    wallet: WalletSnapshotOut


class SettleJobRequest(BaseModel):
    job_token: str = Field(..., min_length=8, max_length=64)
    actual_duration_s: Optional[int] = Field(default=None, ge=1, le=86400)


class SettleJobResponse(BaseModel):
    job_token: str
    status: str
    settled_cents: int
    promo_deducted_cents: int
    paid_deducted_cents: int
    released_surplus_cents: int
    wallet: WalletSnapshotOut


class ReleaseJobRequest(BaseModel):
    job_token: str = Field(..., min_length=8, max_length=64)
    reason_code: str = Field(default="user_cancelled", max_length=64)


class ReleaseJobResponse(BaseModel):
    job_token: str
    status: str
    released_cents: int
    wallet: WalletSnapshotOut
