from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class CloudSettings:
    env: str
    database_url: str
    server_hash_pepper: str
    jwt_secret: str
    jwt_ttl_seconds: int
    promo_expiry_days: int
    stage_1_promo_cents: int
    stage_2_promo_cents: int
    referral_payout_cents: int
    hold_ttl_minutes: int
    stale_processing_minutes: int
    reaper_interval_seconds: int
    stage_1_max_concurrent_jobs: int
    stage_1_max_duration_seconds: int
    stage_2_max_concurrent_jobs: int
    cloud_rate_cents_per_minute: int
    min_job_charge_cents: int
    rush_multiplier: float
    stripe_secret_key: str
    stripe_webhook_secret: str
    twilio_account_sid: str
    twilio_auth_token: str
    twilio_verify_service_sid: str
    asr_provider_url: str
    asr_provider_api_key: str
    cors_origins: tuple[str, ...]
    # off = Cloud Fast-Lane refuses jobs | simulated = test credits only (the job still runs on the customer's PC)
    # | live = real hosted transcription (not built yet: the app does not upload audio to the cloud)
    cloud_transcription: str = "simulated"


def load_settings() -> CloudSettings:
    default_db_path = os.path.join(os.path.dirname(__file__), "cloud_wallet_dev.db")
    cors_raw = os.getenv("CORS_ORIGINS", "http://127.0.0.1:5173,http://localhost:5173")
    env = os.getenv("HOSTED_ENV", "development")
    dev_pepper = "dev-only-verikat-hmac-pepper-change-in-production-7c1e9b4a"
    dev_jwt = "dev-only-verikat-jwt-secret-change-in-production-3f8a2d1c"
    pepper = os.getenv("SERVER_HASH_PEPPER", dev_pepper)
    jwt_secret = os.getenv("JWT_SECRET", dev_jwt)
    if env != "development" and (pepper == dev_pepper or jwt_secret == dev_jwt):
        # the default secrets are public in the source: anyone could forge a login token
        raise RuntimeError("HOSTED_ENV=%s needs its own SERVER_HASH_PEPPER and JWT_SECRET (the built-in defaults are for development only)" % env)
    cloud_tx = os.getenv("CLOUD_TRANSCRIPTION", "simulated" if env == "development" else "off").strip().lower()
    if cloud_tx not in ("off", "simulated", "live"):
        raise RuntimeError("CLOUD_TRANSCRIPTION must be off, simulated or live")
    if cloud_tx == "live":
        raise RuntimeError("CLOUD_TRANSCRIPTION=live is not available: the app does not upload audio to the cloud yet, "
                           "so customers would be charged for transcription that still runs on their own PC")
    return CloudSettings(
        env=env,
        database_url=os.getenv("DATABASE_URL", f"sqlite:///{default_db_path}"),
        server_hash_pepper=pepper,
        jwt_secret=jwt_secret,
        jwt_ttl_seconds=int(os.getenv("JWT_TTL_SECONDS", str(7 * 24 * 3600))),
        promo_expiry_days=int(os.getenv("PROMO_EXPIRY_DAYS", "45")),
        stage_1_promo_cents=int(os.getenv("STAGE_1_PROMO_CENTS", "2500")),
        stage_2_promo_cents=int(os.getenv("STAGE_2_PROMO_CENTS", "7500")),
        referral_payout_cents=int(os.getenv("REFERRAL_PAYOUT_CENTS", "2500")),
        hold_ttl_minutes=int(os.getenv("HOLD_TTL_MINUTES", "20")),
        stale_processing_minutes=int(os.getenv("STALE_PROCESSING_MINUTES", "60")),
        reaper_interval_seconds=int(os.getenv("REAPER_INTERVAL_SECONDS", "300")),
        stage_1_max_concurrent_jobs=int(os.getenv("STAGE_1_MAX_CONCURRENT_JOBS", "1")),
        stage_1_max_duration_seconds=int(os.getenv("STAGE_1_MAX_DURATION_SECONDS", "7200")),
        stage_2_max_concurrent_jobs=int(os.getenv("STAGE_2_MAX_CONCURRENT_JOBS", "5")),
        cloud_rate_cents_per_minute=int(os.getenv("CLOUD_RATE_CENTS_PER_MINUTE", "25")),
        min_job_charge_cents=int(os.getenv("MIN_JOB_CHARGE_CENTS", "25")),
        rush_multiplier=float(os.getenv("RUSH_MULTIPLIER", "1.25")),
        stripe_secret_key=os.getenv("STRIPE_SECRET_KEY", ""),
        stripe_webhook_secret=os.getenv("STRIPE_WEBHOOK_SECRET", ""),
        twilio_account_sid=os.getenv("TWILIO_ACCOUNT_SID", ""),
        twilio_auth_token=os.getenv("TWILIO_AUTH_TOKEN", ""),
        twilio_verify_service_sid=os.getenv("TWILIO_VERIFY_SERVICE_SID", ""),
        asr_provider_url=os.getenv("ASR_PROVIDER_URL", ""),
        asr_provider_api_key=os.getenv("ASR_PROVIDER_API_KEY", ""),
        cors_origins=tuple(o.strip() for o in cors_raw.split(",") if o.strip()),
        cloud_transcription=cloud_tx,
    )
