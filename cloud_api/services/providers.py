from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import uuid
from dataclasses import dataclass

import httpx
from fastapi import HTTPException, status

from ..config import CloudSettings


@dataclass(frozen=True)
class PhoneLookupResult:
    carrier_type: str  # mobile | voip | landline | unknown
    phone_risk_flag: bool
    otp_valid: bool


@dataclass(frozen=True)
class CardVerificationResult:
    payment_method_id: str
    card_fingerprint: str
    brand: str
    last4: str
    exp_month: int
    exp_year: int
    funding: str  # credit | debit | prepaid | unknown


@dataclass(frozen=True)
class ChargeResult:
    charge_id: str
    status: str


@dataclass(frozen=True)
class AsrDispatchResult:
    asr_job_id: str
    transcript_preview: str


class VerificationProvider:
    """Wraps Twilio Lookup v2 + Verify (live when configured, deterministic sandbox otherwise)."""

    def verify_phone_and_otp(
        self,
        e164_phone: str,
        otp_code: str,
        settings: CloudSettings,
    ) -> PhoneLookupResult:
        if settings.twilio_account_sid and settings.twilio_auth_token:
            return self._twilio_live_check(e164_phone, otp_code, settings)
        return self._dev_phone_check(e164_phone, otp_code)

    def _twilio_live_check(
        self,
        e164_phone: str,
        otp_code: str,
        settings: CloudSettings,
    ) -> PhoneLookupResult:
        auth = (settings.twilio_account_sid, settings.twilio_auth_token)
        with httpx.Client(timeout=10.0) as client:
            lookup_resp = client.get(
                f"https://lookups.twilio.com/v2/PhoneNumbers/{e164_phone}",
                params={"Fields": "line_type_intelligence"},
                auth=auth,
            )
            if lookup_resp.status_code >= 400:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail={"code": "PHONE_LOOKUP_FAILED", "message": "Unable to verify carrier type right now."},
                )
            lookup_data = lookup_resp.json()
            line_type = (
                lookup_data.get("line_type_intelligence", {}).get("type") or "unknown"
            ).lower()
            if settings.twilio_verify_service_sid:
                verify_resp = client.post(
                    f"https://verify.twilio.com/v2/Services/{settings.twilio_verify_service_sid}/VerificationCheck",
                    data={"To": e164_phone, "Code": otp_code},
                    auth=auth,
                )
                otp_valid = (
                    verify_resp.status_code < 400
                    and verify_resp.json().get("status") == "approved"
                )
            else:
                otp_valid = len(otp_code.strip()) >= 4
        return PhoneLookupResult(
            carrier_type=line_type,
            phone_risk_flag=(line_type in ("voip", "nonfixedvoip", "fixedvoip", "tollfree")),
            otp_valid=otp_valid,
        )

    def _dev_phone_check(self, e164_phone: str, otp_code: str) -> PhoneLookupResult:
        cleaned_code = otp_code.strip()
        if cleaned_code == "000000" or len(cleaned_code) < 4:
            return PhoneLookupResult(carrier_type="mobile", phone_risk_flag=False, otp_valid=False)
        if e164_phone.endswith("5550199") or cleaned_code == "888888":
            return PhoneLookupResult(carrier_type="voip", phone_risk_flag=True, otp_valid=True)
        if e164_phone.endswith("5550188"):
            return PhoneLookupResult(carrier_type="landline", phone_risk_flag=False, otp_valid=True)
        risk_flag = e164_phone.endswith("5550177")
        return PhoneLookupResult(carrier_type="mobile", phone_risk_flag=risk_flag, otp_valid=True)


class StripeProvider:
    """Backend-only Stripe SetupIntent / PaymentMethod / PaymentIntent adapter."""

    def create_setup_intent(
        self,
        *,
        user_id: str,
        stripe_customer_id: str | None,
        settings: CloudSettings,
    ) -> tuple[str, str, str]:
        if settings.stripe_secret_key:
            headers = {"Authorization": f"Bearer {settings.stripe_secret_key}"}
            with httpx.Client(timeout=12.0) as client:
                cust_id = stripe_customer_id
                if not cust_id:
                    c_resp = client.post(
                        "https://api.stripe.com/v1/customers",
                        headers=headers,
                        data={"metadata[user_id]": user_id},
                    )
                    if c_resp.status_code >= 400:
                        raise HTTPException(
                            status_code=status.HTTP_502_BAD_GATEWAY,
                            detail={"code": "STRIPE_CUSTOMER_ERROR", "message": "Failed to initialize billing customer."},
                        )
                    cust_id = c_resp.json()["id"]
                si_resp = client.post(
                    "https://api.stripe.com/v1/setup_intents",
                    headers=headers,
                    data={"customer": cust_id, "usage": "off_session"},
                )
                if si_resp.status_code >= 400:
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail={"code": "STRIPE_SETUP_INTENT_ERROR", "message": "Failed to initialize card setup."},
                    )
                return cust_id, si_resp.json()["client_secret"], "stripe"

        cust_id = stripe_customer_id or f"cus_dev_{user_id[:12]}"
        client_secret = f"seti_dev_{uuid.uuid4().hex[:16]}_secret_{uuid.uuid4().hex[:12]}"
        return cust_id, client_secret, "dev_simulated"

    def inspect_payment_method(
        self,
        *,
        payment_method_id: str,
        settings: CloudSettings,
        card_last4: str | None = None,
        card_brand: str | None = None,
        exp_month: int | None = None,
        exp_year: int | None = None,
        funding: str | None = None,
        card_fingerprint_override: str | None = None,
    ) -> CardVerificationResult:
        if settings.stripe_secret_key:
            headers = {"Authorization": f"Bearer {settings.stripe_secret_key}"}
            with httpx.Client(timeout=12.0) as client:
                resp = client.get(
                    f"https://api.stripe.com/v1/payment_methods/{payment_method_id}",
                    headers=headers,
                )
                if resp.status_code >= 400:
                    raise HTTPException(
                        status_code=status.HTTP_402_PAYMENT_REQUIRED,
                        detail={"code": "CARD_VERIFICATION_FAILED", "message": "Stripe could not verify payment method."},
                    )
                pm = resp.json()
                card = pm.get("card") or {}
                return CardVerificationResult(
                    payment_method_id=pm["id"],
                    card_fingerprint=str(card.get("fingerprint") or pm["id"]),
                    brand=str(card.get("brand") or "card").title(),
                    last4=str(card.get("last4") or "0000"),
                    exp_month=int(card.get("exp_month") or 12),
                    exp_year=int(card.get("exp_year") or 2030),
                    funding=str(card.get("funding") or "unknown").lower(),
                )

        # Deterministic sandbox inspection
        pm_low = payment_method_id.lower()
        if "decline" in pm_low or "insufficient" in pm_low:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail={"code": "CARD_DECLINED", "message": "Your card was declined during $0 authorization check."},
            )
        resolved_funding = (funding or ("prepaid" if "prepaid" in pm_low else "credit")).lower()
        last4 = card_last4 or ("0099" if "prepaid" in pm_low else "4242")
        brand = card_brand or "Visa"
        month = exp_month or 12
        year = exp_year or 2029
        fp = card_fingerprint_override or hashlib.sha256(
            f"devfp:{brand.lower()}:{last4}:{month}:{year}:{payment_method_id}".encode()
        ).hexdigest()[:24]
        return CardVerificationResult(
            payment_method_id=payment_method_id,
            card_fingerprint=fp,
            brand=brand,
            last4=last4,
            exp_month=month,
            exp_year=year,
            funding=resolved_funding,
        )

    def charge_topup(
        self,
        *,
        amount_cents: int,
        stripe_customer_id: str,
        payment_method_id: str,
        idempotency_key: str,
        settings: CloudSettings,
    ) -> ChargeResult:
        if settings.stripe_secret_key:
            headers = {
                "Authorization": f"Bearer {settings.stripe_secret_key}",
                "Idempotency-Key": idempotency_key,
            }
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(
                    "https://api.stripe.com/v1/payment_intents",
                    headers=headers,
                    data={
                        "amount": str(amount_cents),
                        "currency": "usd",
                        "customer": stripe_customer_id,
                        "payment_method": payment_method_id,
                        "confirm": "true",
                        "off_session": "true",
                        "statement_descriptor_suffix": "VKPRO TOOLS",
                    },
                )
                if resp.status_code >= 400:
                    raise HTTPException(
                        status_code=status.HTTP_402_PAYMENT_REQUIRED,
                        detail={"code": "TOPUP_DECLINED", "message": "Card charge failed during top-up."},
                    )
                pi = resp.json()
                return ChargeResult(charge_id=pi["id"], status=pi.get("status", "succeeded"))

        if "decline" in payment_method_id.lower():
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail={"code": "TOPUP_DECLINED", "message": "Card charge declined in test sandbox."},
            )
        return ChargeResult(charge_id=f"pi_dev_{uuid.uuid4().hex[:14]}", status="succeeded")


class MediaAsrProvider:
    """Server-side ffprobe duration verification + upstream Cloud ASR proxy."""

    def measure_media_duration_seconds(self, media_path: str) -> int:
        if not media_path or not os.path.exists(media_path):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "MEDIA_NOT_FOUND", "message": "Media file missing on server staging path."},
            )
        ffprobe_bin = shutil.which("ffprobe")
        if not ffprobe_bin:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail={"code": "FFPROBE_UNAVAILABLE", "message": "ffprobe binary not found for server-side metering."},
            )
        proc = subprocess.run(
            [
                ffprobe_bin,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                media_path,
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if proc.returncode != 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "INVALID_MEDIA_FILE", "message": "Could not inspect media duration via ffprobe."},
            )
        try:
            payload = json.loads(proc.stdout or "{}")
            duration = float(payload["format"]["duration"])
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "INVALID_MEDIA_DURATION", "message": "Media file reported invalid duration."},
            ) from exc
        if duration <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "EMPTY_MEDIA_DURATION", "message": "Media duration must be greater than zero."},
            )
        return max(1, int(round(duration)))

    def dispatch_to_asr(
        self,
        *,
        job_token: str,
        duration_s: int,
        rush: bool,
        settings: CloudSettings,
    ) -> AsrDispatchResult:
        if settings.asr_provider_url and settings.asr_provider_api_key:
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(
                    settings.asr_provider_url,
                    headers={"Authorization": f"Bearer {settings.asr_provider_api_key}"},
                    json={"job_token": job_token, "duration_s": duration_s, "rush": rush},
                )
                if resp.status_code >= 400:
                    raise HTTPException(
                        status_code=status.HTTP_502_BAD_GATEWAY,
                        detail={"code": "ASR_DISPATCH_FAILED", "message": "Cloud Fast-Lane ASR provider unavailable."},
                    )
                data = resp.json()
                return AsrDispatchResult(
                    asr_job_id=str(data.get("id") or f"asr_{job_token[:10]}"),
                    transcript_preview=str(data.get("preview") or ""),
                )

        return AsrDispatchResult(
            asr_job_id=f"asr_dev_{job_token[:12]}",
            transcript_preview="[Cloud Fast-Lane ASR queued cleanly via backend proxy]",
        )
