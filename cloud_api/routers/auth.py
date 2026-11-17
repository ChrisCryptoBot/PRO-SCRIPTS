from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import CloudSettings
from ..deps import get_current_user, get_db, get_settings
from ..models import Device, PaymentMethod, TrialClaim, User, WalletBalance, WalletTransaction
from ..schemas import (
    AuthResponse,
    AuthUserOut,
    DeviceRegisterRequest,
    DeviceRegisterResponse,
    LoginRequest,
    SetupIntentResponse,
    SignupRequest,
    VerifyCardRequest,
    VerifyCardResponse,
    VerifyStage1Request,
    VerifyStage1Response,
)
from ..security import (
    canonicalize_email,
    compute_risk_score,
    create_access_token,
    generate_referral_code,
    hash_password,
    hmac_sha256_hex,
    normalize_e164_phone,
    verify_password,
)
from ..services.providers import StripeProvider, VerificationProvider
from ..services.wallet_ops import as_utc, lock_wallet_for_update, utcnow, wallet_snapshot

router = APIRouter(tags=["auth"])


def _user_out(user: User) -> AuthUserOut:
    return AuthUserOut(
        id=user.id,
        display_name=user.display_name,
        email_domain=user.email_domain,
        trust_level=user.trust_level,  # type: ignore[arg-type]
        referral_code=user.referral_code,
        phone_carrier_type=user.phone_carrier_type,
        phone_risk_flag=user.phone_risk_flag,
        risk_score=user.risk_score,
    )


def _upsert_device(
    db: Session,
    device_fingerprint: str | None,
    user_id: str,
    pepper: str,
) -> tuple[Device | None, bool]:
    if not device_fingerprint or len(device_fingerprint.strip()) < 8:
        return None, False
    d_hmac = hmac_sha256_hex(device_fingerprint.strip(), pepper)
    existing = db.execute(select(Device).where(Device.device_hmac == d_hmac)).scalar_one_or_none()
    if existing is None:
        dev = Device(
            device_hmac=d_hmac,
            promo_claimed=False,
            first_seen_user_id=user_id,
            last_seen_at=utcnow(),
        )
        db.add(dev)
        db.flush()
        return dev, False
    existing.last_seen_at = utcnow()
    return existing, bool(existing.promo_claimed)


@router.post("/api/devices/register", response_model=DeviceRegisterResponse)
def register_device(
    req: DeviceRegisterRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: CloudSettings = Depends(get_settings),
):
    dev, already_claimed = _upsert_device(db, req.device_fingerprint, current_user.id, settings.server_hash_pepper)
    assert dev is not None
    db.commit()
    return DeviceRegisterResponse(
        device_hmac=dev.device_hmac,
        promo_claimed_on_device=already_claimed,
        promo_eligible_for_stage1=not already_claimed,
        secondary_promo_eligible_with_card=True,
    )


@router.post("/api/auth/signup", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def signup(
    req: SignupRequest,
    db: Session = Depends(get_db),
    settings: CloudSettings = Depends(get_settings),
):
    canonical_email, domain = canonicalize_email(req.email)
    email_hmac = hmac_sha256_hex(canonical_email, settings.server_hash_pepper)

    existing = db.execute(select(User).where(User.email_canonical_hmac == email_hmac)).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "EMAIL_ALREADY_REGISTERED",
                "message": "An account with this email already exists. Please sign in.",
            },
        )

    referred_by_id: str | None = None
    if req.referral_code and req.referral_code.strip():
        ref_user = db.execute(
            select(User).where(User.referral_code == req.referral_code.strip().upper())
        ).scalar_one_or_none()
        if ref_user is not None:
            referred_by_id = ref_user.id

    is_alias = canonical_email != req.email.strip().lower()
    device_hmac: str | None = None
    device_conflict = False
    if req.device_fingerprint and len(req.device_fingerprint.strip()) >= 8:
        device_hmac = hmac_sha256_hex(req.device_fingerprint.strip(), settings.server_hash_pepper)
        existing_dev = db.execute(select(Device).where(Device.device_hmac == device_hmac)).scalar_one_or_none()
        if existing_dev is not None and existing_dev.promo_claimed:
            device_conflict = True

    ref_code = generate_referral_code(req.display_name)
    while db.execute(select(User).where(User.referral_code == ref_code)).scalar_one_or_none() is not None:
        ref_code = generate_referral_code(req.display_name)

    user = User(
        display_name=req.display_name.strip(),
        email_domain=domain,
        email_canonical_hmac=email_hmac,
        password_hash=hash_password(req.password),
        trust_level="unverified",
        referral_code=ref_code,
        referred_by_user_id=referred_by_id,
        risk_score=compute_risk_score(
            is_gmail_plus_or_dot_alias=is_alias,
            device_conflict=device_conflict,
            phone_risk_flag=False,
        ),
    )
    db.add(user)
    db.flush()

    wallet = WalletBalance(
        user_id=user.id,
        promo_cents=0,
        paid_cents=0,
        held_cents=0,
    )
    db.add(wallet)
    _upsert_device(db, req.device_fingerprint, user.id, settings.server_hash_pepper)
    db.commit()
    db.refresh(wallet)

    token = create_access_token(user.id, user.trust_level, settings.jwt_secret, settings.jwt_ttl_seconds)
    return AuthResponse(
        access_token=token,
        user=_user_out(user),
        wallet=wallet_snapshot(wallet),
        device_promo_eligible=not device_conflict,
    )


@router.post("/api/auth/login", response_model=AuthResponse)
def login(
    req: LoginRequest,
    db: Session = Depends(get_db),
    settings: CloudSettings = Depends(get_settings),
):
    canonical_email, _ = canonicalize_email(req.email)
    email_hmac = hmac_sha256_hex(canonical_email, settings.server_hash_pepper)
    user = db.execute(select(User).where(User.email_canonical_hmac == email_hmac)).scalar_one_or_none()
    if user is None or not verify_password(req.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "INVALID_CREDENTIALS", "message": "Invalid email or password."},
        )
    _, device_claimed = _upsert_device(db, req.device_fingerprint, user.id, settings.server_hash_pepper)
    wallet = lock_wallet_for_update(db, user.id)
    db.commit()
    token = create_access_token(user.id, user.trust_level, settings.jwt_secret, settings.jwt_ttl_seconds)
    return AuthResponse(
        access_token=token,
        user=_user_out(user),
        wallet=wallet_snapshot(wallet),
        device_promo_eligible=not device_claimed,
    )


@router.post("/api/auth/verify-stage-1", response_model=VerifyStage1Response)
def verify_stage_1(
    req: VerifyStage1Request,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: CloudSettings = Depends(get_settings),
):
    e164_phone = normalize_e164_phone(req.phone)
    verifier: VerificationProvider = request.app.state.verification_provider
    lookup = verifier.verify_phone_and_otp(e164_phone, req.otp_code, settings)

    if not lookup.otp_valid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "INVALID_OTP", "message": "Invalid or expired verification code."},
        )
    if lookup.carrier_type in ("voip", "nonfixedvoip", "fixedvoip", "tollfree"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "VOIP_CARRIER_BLOCKED",
                "message": "Virtual / VoIP numbers are not accepted for Cloud verification. Use a mobile carrier number.",
            },
        )

    phone_hmac = hmac_sha256_hex(e164_phone, settings.server_hash_pepper)
    existing_phone_user = db.execute(
        select(User).where(User.phone_hmac == phone_hmac, User.id != current_user.id)
    ).scalar_one_or_none()
    if existing_phone_user is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "PHONE_ALREADY_REGISTERED",
                "message": "This phone number is already verified on another account.",
            },
        )

    dev, device_claimed = _upsert_device(db, req.device_fingerprint, current_user.id, settings.server_hash_pepper)
    device_hmac = dev.device_hmac if dev is not None else None

    current_user.phone_hmac = phone_hmac
    current_user.phone_carrier_type = lookup.carrier_type
    current_user.phone_risk_flag = lookup.phone_risk_flag
    if current_user.trust_level == "unverified":
        current_user.trust_level = "stage_1_email_phone"
    if lookup.phone_risk_flag:
        current_user.risk_score += 25

    wallet = lock_wallet_for_update(db, current_user.id)

    # Check Stage 1 promo eligibility across user, phone, and device
    existing_user_s1 = db.execute(
        select(TrialClaim).where(TrialClaim.user_id == current_user.id, TrialClaim.stage == 1)
    ).scalar_one_or_none()
    existing_phone_s1 = db.execute(
        select(TrialClaim).where(TrialClaim.phone_hmac == phone_hmac, TrialClaim.stage == 1)
    ).scalar_one_or_none()
    existing_device_s1 = (
        db.execute(select(TrialClaim).where(TrialClaim.device_hmac == device_hmac, TrialClaim.stage == 1)).scalar_one_or_none()
        if device_hmac
        else None
    )

    promo_granted = False
    granted_cents = 0
    promo_reason = "ELIGIBLE"

    if existing_user_s1 is not None:
        promo_reason = "STAGE_1_ALREADY_CLAIMED_ON_ACCOUNT"
    elif existing_phone_s1 is not None:
        promo_reason = "PHONE_ALREADY_CLAIMED_STAGE_1"
    elif device_claimed or existing_device_s1 is not None:
        promo_reason = "DEVICE_PROMO_ALREADY_CLAIMED"
        current_user.risk_score += 20
    else:
        granted_cents = settings.stage_1_promo_cents
        promo_granted = True
        expires_at = utcnow() + timedelta(days=settings.promo_expiry_days)
        wallet.promo_cents += granted_cents
        wallet.promo_expires_at = expires_at
        wallet.updated_at = utcnow()

        if dev is not None:
            dev.promo_claimed = True

        db.add(
            TrialClaim(
                user_id=current_user.id,
                stage=1,
                email_canonical_hmac=current_user.email_canonical_hmac,
                phone_hmac=phone_hmac,
                device_hmac=device_hmac,
                card_fingerprint=None,
                granted_cents=granted_cents,
            )
        )
        db.add(
            WalletTransaction(
                user_id=current_user.id,
                amount_cents=granted_cents,
                promo_delta_cents=granted_cents,
                paid_delta_cents=0,
                type="promo_stage1",
                idempotency_key=f"stage1-promo:{current_user.id}",
                reference_id="stage_1_verification",
                reason_code="STAGE_1_UNLOCK_25",
            )
        )

    db.commit()
    db.refresh(wallet)
    return VerifyStage1Response(
        trust_level=current_user.trust_level,  # type: ignore[arg-type]
        promo_granted=promo_granted,
        granted_cents=granted_cents,
        promo_reason=promo_reason,
        phone_carrier_type=current_user.phone_carrier_type,
        phone_risk_flag=current_user.phone_risk_flag,
        wallet=wallet_snapshot(wallet),
    )


@router.post("/api/auth/setup-intent", response_model=SetupIntentResponse)
def create_setup_intent(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: CloudSettings = Depends(get_settings),
):
    stripe: StripeProvider = request.app.state.stripe_provider
    cust_id, client_secret, mode = stripe.create_setup_intent(
        user_id=current_user.id,
        stripe_customer_id=current_user.stripe_customer_id,
        settings=settings,
    )
    if current_user.stripe_customer_id != cust_id:
        current_user.stripe_customer_id = cust_id
        db.commit()
    return SetupIntentResponse(
        client_secret=client_secret,
        stripe_customer_id=cust_id,
        mode=mode,  # type: ignore[arg-type]
    )


@router.post("/api/auth/verify-card", response_model=VerifyCardResponse)
def verify_card(
    req: VerifyCardRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    settings: CloudSettings = Depends(get_settings),
):
    if current_user.trust_level == "unverified":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "STAGE_1_REQUIRED_FIRST",
                "message": "Complete email and mobile SMS verification before verifying a billing card.",
            },
        )

    stripe: StripeProvider = request.app.state.stripe_provider
    card = stripe.inspect_payment_method(
        payment_method_id=req.payment_method_id,
        settings=settings,
        card_last4=req.card_last4,
        card_brand=req.card_brand,
        exp_month=req.exp_month,
        exp_year=req.exp_year,
        funding=req.funding,
        card_fingerprint_override=req.card_fingerprint_override,
    )

    if card.funding == "prepaid":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "code": "PREPAID_CARD_REJECTED",
                "message": "Prepaid or virtual gift cards cannot be used to unlock promotional cloud credits.",
            },
        )

    existing_card = db.execute(
        select(PaymentMethod).where(PaymentMethod.stripe_card_fingerprint == card.card_fingerprint)
    ).scalar_one_or_none()
    if existing_card is not None and existing_card.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "CARD_FINGERPRINT_ALREADY_USED",
                "message": "This payment card is already linked to another VeriKat account.",
            },
        )

    if existing_card is None:
        # Clear previous default flags for this user cleanly
        for pm in db.execute(select(PaymentMethod).where(PaymentMethod.user_id == current_user.id)).scalars().all():
            pm.is_default = False
        db.add(
            PaymentMethod(
                user_id=current_user.id,
                stripe_payment_method_id=card.payment_method_id,
                stripe_card_fingerprint=card.card_fingerprint,
                brand=card.brand,
                last4=card.last4,
                exp_month=card.exp_month,
                exp_year=card.exp_year,
                funding=card.funding,
                is_default=True,
            )
        )

    if not current_user.stripe_customer_id:
        current_user.stripe_customer_id = f"cus_dev_{current_user.id[:12]}"

    current_user.trust_level = "stage_2_card"
    wallet = lock_wallet_for_update(db, current_user.id)

    existing_user_s2 = db.execute(
        select(TrialClaim).where(TrialClaim.user_id == current_user.id, TrialClaim.stage == 2)
    ).scalar_one_or_none()
    existing_card_s2 = db.execute(
        select(TrialClaim).where(TrialClaim.card_fingerprint == card.card_fingerprint, TrialClaim.stage == 2)
    ).scalar_one_or_none()

    dev, _ = _upsert_device(db, req.device_fingerprint, current_user.id, settings.server_hash_pepper)
    dev_hmac_for_s2: str | None = dev.device_hmac if dev is not None else None
    if dev_hmac_for_s2 is not None:
        # Shared office PCs allow a secondary verified reporter after card check:
        # only bind device_hmac in stage-2 claim if unused on stage-2 so unique index stays valid.
        existing_dev_s2 = db.execute(
            select(TrialClaim).where(TrialClaim.device_hmac == dev_hmac_for_s2, TrialClaim.stage == 2)
        ).scalar_one_or_none()
        if existing_dev_s2 is not None:
            dev_hmac_for_s2 = None

    promo_granted = False
    granted_cents = 0
    promo_reason = "ELIGIBLE"

    if existing_user_s2 is not None:
        promo_reason = "STAGE_2_ALREADY_CLAIMED_ON_ACCOUNT"
    elif existing_card_s2 is not None:
        promo_reason = "CARD_ALREADY_CLAIMED_STAGE_2"
    else:
        granted_cents = settings.stage_2_promo_cents
        promo_granted = True
        expires_at = utcnow() + timedelta(days=settings.promo_expiry_days)
        wallet.promo_cents += granted_cents
        cur_exp = as_utc(wallet.promo_expires_at)
        if cur_exp is None or cur_exp < expires_at:
            wallet.promo_expires_at = expires_at
        wallet.updated_at = utcnow()

        db.add(
            TrialClaim(
                user_id=current_user.id,
                stage=2,
                email_canonical_hmac=current_user.email_canonical_hmac,
                phone_hmac=current_user.phone_hmac,
                device_hmac=dev_hmac_for_s2,
                card_fingerprint=card.card_fingerprint,
                granted_cents=granted_cents,
            )
        )
        db.add(
            WalletTransaction(
                user_id=current_user.id,
                amount_cents=granted_cents,
                promo_delta_cents=granted_cents,
                paid_delta_cents=0,
                type="promo_stage2",
                idempotency_key=f"stage2-promo:{current_user.id}",
                reference_id=card.payment_method_id,
                reason_code="STAGE_2_CARD_UNLOCK_75",
            )
        )

    # Delayed referral payout: triggered only once referred user verifies non-prepaid card in Stage 2
    referral_triggered = False
    if current_user.referred_by_user_id and current_user.referred_by_user_id != current_user.id:
        ref_idem = f"referral-stage2:{current_user.id}"
        already_paid_ref = db.execute(
            select(WalletTransaction).where(WalletTransaction.idempotency_key == ref_idem)
        ).scalar_one_or_none()
        if already_paid_ref is None:
            referrer_wallet = lock_wallet_for_update(db, current_user.referred_by_user_id)
            bonus = settings.referral_payout_cents
            referrer_wallet.promo_cents += bonus
            ref_exp = utcnow() + timedelta(days=settings.promo_expiry_days)
            cur_ref_exp = as_utc(referrer_wallet.promo_expires_at)
            if cur_ref_exp is None or cur_ref_exp < ref_exp:
                referrer_wallet.promo_expires_at = ref_exp
            referrer_wallet.updated_at = utcnow()
            db.add(
                WalletTransaction(
                    user_id=current_user.referred_by_user_id,
                    amount_cents=bonus,
                    promo_delta_cents=bonus,
                    paid_delta_cents=0,
                    type="referral_reward",
                    idempotency_key=ref_idem,
                    reference_id=current_user.id,
                    reason_code="REFERRED_USER_STAGE_2_VERIFIED",
                )
            )
            referral_triggered = True

    db.commit()
    db.refresh(wallet)
    return VerifyCardResponse(
        trust_level=current_user.trust_level,  # type: ignore[arg-type]
        promo_granted=promo_granted,
        granted_cents=granted_cents,
        promo_reason=promo_reason,
        referral_payout_triggered=referral_triggered,
        payment_method_id=card.payment_method_id,
        brand=card.brand,
        last4=card.last4,
        funding=card.funding,
        wallet=wallet_snapshot(wallet),
    )
