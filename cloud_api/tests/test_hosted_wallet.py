from __future__ import annotations

import os
import sys
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from cloud_api.config import CloudSettings  # noqa: E402
from cloud_api.main import create_app  # noqa: E402
from cloud_api.models import CloudJobHold, TrialClaim, User, WalletBalance  # noqa: E402
from cloud_api.services.wallet_ops import reap_expired_holds, utcnow  # noqa: E402


def _make_test_app(tmp_path):
    db_file = tmp_path / "test_wallet.db"
    settings = CloudSettings(
        env="test",
        database_url=f"sqlite:///{db_file}",
        server_hash_pepper="test-pepper-1234567890-verikat-pro-secret-hmac",
        jwt_secret="test-jwt-secret-1234567890-verikat-pro-hs256-key",
        jwt_ttl_seconds=3600,
        promo_expiry_days=45,
        stage_1_promo_cents=2500,
        stage_2_promo_cents=7500,
        referral_payout_cents=2500,
        hold_ttl_minutes=20,
        stale_processing_minutes=60,
        reaper_interval_seconds=300,
        stage_1_max_concurrent_jobs=1,
        stage_1_max_duration_seconds=7200,
        stage_2_max_concurrent_jobs=5,
        cloud_rate_cents_per_minute=25,
        min_job_charge_cents=25,
        rush_multiplier=1.25,
        stripe_secret_key="",
        stripe_webhook_secret="",
        twilio_account_sid="",
        twilio_auth_token="",
        twilio_verify_service_sid="",
        asr_provider_url="",
        asr_provider_api_key="",
        cors_origins=("http://127.0.0.1:5173",),
    )
    app = create_app(settings_override=settings, enable_background_reaper=False)
    return app, settings


def test_email_canonicalization_disposable_and_hmac_privacy(tmp_path):
    app, _ = _make_test_app(tmp_path)
    with TestClient(app) as client:
        bad = client.post(
            "/api/auth/signup",
            json={
                "display_name": "Throw Away",
                "email": "temp@mailinator.com",
                "password": "Password123!",
            },
        )
        assert bad.status_code == 400
        assert bad.json()["detail"]["code"] == "DISPOSABLE_EMAIL_BLOCKED"

        ok = client.post(
            "/api/auth/signup",
            json={
                "display_name": "Jordan Vance",
                "email": "Sample.User.0001+work@googlemail.com",
                "password": "Password123!",
                "device_fingerprint": "device-fp-alpha-001",
            },
        )
        assert ok.status_code == 201
        data = ok.json()
        assert data["user"]["trust_level"] == "unverified"
        assert data["wallet"]["balance_cents"] == 0

        # Canonical alias collision (+tag / dot / googlemail -> gmail) must be rejected
        dup = client.post(
            "/api/auth/signup",
            json={
                "display_name": "Jordan Alt",
                "email": "sampleuser0001+alt@gmail.com",
                "password": "Password123!",
            },
        )
        assert dup.status_code == 409
        assert dup.json()["detail"]["code"] == "EMAIL_ALREADY_REGISTERED"

        # Confirm DB never stores raw email
        db = app.state.SessionLocal()
        try:
            u = db.get(User, data["user"]["id"])
            assert u is not None
            assert len(u.email_canonical_hmac) == 64
            assert "sampleuser0001" not in u.email_canonical_hmac.lower()
        finally:
            db.close()


def test_progressive_trust_device_conflict_card_and_referral_payout(tmp_path):
    app, _ = _make_test_app(tmp_path)
    with TestClient(app) as client:
        # Referrer signs up & verifies Stage 1
        ref_res = client.post(
            "/api/auth/signup",
            json={
                "display_name": "Referrer Rep",
                "email": "ref@lawfirm.com",
                "password": "Password123!",
                "device_fingerprint": "device-fp-referrer",
            },
        ).json()
        ref_token = ref_res["access_token"]
        ref_code = ref_res["user"]["referral_code"]

        # Unverified cannot reserve cloud jobs or verify card directly
        unv_job = client.post(
            "/api/cloud-jobs/reserve",
            json={"estimated_duration_s": 60, "rush": False},
            headers={"Authorization": f"Bearer {ref_token}", "Idempotency-Key": "r-unv"},
        )
        assert unv_job.status_code == 403

        unv_card = client.post(
            "/api/auth/verify-card",
            json={"payment_method_id": "pm_valid_1"},
            headers={"Authorization": f"Bearer {ref_token}"},
        )
        assert unv_card.status_code == 403

        # VoIP blocked, invalid OTP blocked, mobile OTP succeeds -> +$25.00
        voip = client.post(
            "/api/auth/verify-stage-1",
            json={"phone": "(512) 555-0199", "otp_code": "123456", "device_fingerprint": "device-fp-referrer"},
            headers={"Authorization": f"Bearer {ref_token}"},
        )
        assert voip.status_code == 400
        assert voip.json()["detail"]["code"] == "VOIP_CARRIER_BLOCKED"

        bad_otp = client.post(
            "/api/auth/verify-stage-1",
            json={"phone": "(512) 555-0148", "otp_code": "000000"},
            headers={"Authorization": f"Bearer {ref_token}"},
        )
        assert bad_otp.status_code == 400

        s1 = client.post(
            "/api/auth/verify-stage-1",
            json={"phone": "(512) 555-0148", "otp_code": "123456", "device_fingerprint": "device-fp-referrer"},
            headers={"Authorization": f"Bearer {ref_token}"},
        )
        assert s1.status_code == 200
        assert s1.json()["promo_granted"] is True
        assert s1.json()["granted_cents"] == 2500
        assert s1.json()["wallet"]["promo_cents"] == 2500

        # New invited user on a DIFFERENT device gets +25 in Stage 1, NO referral payout yet
        inv_res = client.post(
            "/api/auth/signup",
            json={
                "display_name": "Invited Rep",
                "email": "invited@court.org",
                "password": "Password123!",
                "referral_code": ref_code,
                "device_fingerprint": "device-fp-invited",
            },
        ).json()
        inv_token = inv_res["access_token"]
        client.post(
            "/api/auth/verify-stage-1",
            json={"phone": "(713) 555-0111", "otp_code": "654321", "device_fingerprint": "device-fp-invited"},
            headers={"Authorization": f"Bearer {inv_token}"},
        )
        ref_bal_before = client.get("/api/wallet/balance", headers={"Authorization": f"Bearer {ref_token}"}).json()
        assert ref_bal_before["promo_cents"] == 2500  # Not paid until Stage 2 card verified

        # Prepaid card rejected
        prepaid = client.post(
            "/api/auth/verify-card",
            json={"payment_method_id": "pm_prepaid_test", "funding": "prepaid"},
            headers={"Authorization": f"Bearer {inv_token}"},
        )
        assert prepaid.status_code == 400
        assert prepaid.json()["detail"]["code"] == "PREPAID_CARD_REJECTED"

        # Valid credit card -> Stage 2 +$75.00 (= $100.00) AND triggers +$25.00 referral reward!
        si = client.post("/api/auth/setup-intent", headers={"Authorization": f"Bearer {inv_token}"})
        assert si.status_code == 200
        assert si.json()["client_secret"].startswith("seti_")

        s2 = client.post(
            "/api/auth/verify-card",
            json={
                "payment_method_id": "pm_visa_4242",
                "card_last4": "4242",
                "card_brand": "Visa",
                "funding": "credit",
                "card_fingerprint_override": "fp-shared-card-xyz",
                "device_fingerprint": "device-fp-invited",
            },
            headers={"Authorization": f"Bearer {inv_token}"},
        )
        assert s2.status_code == 200
        s2_data = s2.json()
        assert s2_data["trust_level"] == "stage_2_card"
        assert s2_data["promo_granted"] is True
        assert s2_data["granted_cents"] == 7500
        assert s2_data["wallet"]["promo_cents"] == 10000
        assert s2_data["referral_payout_triggered"] is True

        ref_bal_after = client.get("/api/wallet/balance", headers={"Authorization": f"Bearer {ref_token}"}).json()
        assert ref_bal_after["promo_cents"] == 5000  # 2500 Stage 1 + 2500 referral reward

        # Second account on referrer's shared PC passes Stage 1 verification, gets promo_granted=False
        shared_res = client.post(
            "/api/auth/signup",
            json={
                "display_name": "Shared PC Scopist",
                "email": "scopist@lawfirm.com",
                "password": "Password123!",
                "device_fingerprint": "device-fp-referrer",
            },
        ).json()
        shared_tok = shared_res["access_token"]
        shared_s1 = client.post(
            "/api/auth/verify-stage-1",
            json={"phone": "(214) 555-0133", "otp_code": "123456", "device_fingerprint": "device-fp-referrer"},
            headers={"Authorization": f"Bearer {shared_tok}"},
        ).json()
        assert shared_s1["trust_level"] == "stage_1_email_phone"
        assert shared_s1["promo_granted"] is False
        assert shared_s1["wallet"]["promo_cents"] == 0

        # Same card fingerprint blocked across accounts
        dup_card = client.post(
            "/api/auth/verify-card",
            json={
                "payment_method_id": "pm_visa_copy",
                "card_fingerprint_override": "fp-shared-card-xyz",
                "funding": "credit",
            },
            headers={"Authorization": f"Bearer {shared_tok}"},
        )
        assert dup_card.status_code == 409
        assert dup_card.json()["detail"]["code"] == "CARD_FINGERPRINT_ALREADY_USED"

        # Secondary shared-PC user with a NEW unique card DOES unlock Stage 2 +$75!
        shared_s2 = client.post(
            "/api/auth/verify-card",
            json={
                "payment_method_id": "pm_mc_5555",
                "card_last4": "5555",
                "card_brand": "Mastercard",
                "funding": "credit",
                "card_fingerprint_override": "fp-unique-scopist-card",
                "device_fingerprint": "device-fp-referrer",
            },
            headers={"Authorization": f"Bearer {shared_tok}"},
        )
        assert shared_s2.status_code == 200
        assert shared_s2.json()["promo_granted"] is True
        assert shared_s2.json()["wallet"]["promo_cents"] == 7500


def test_cloud_job_reserve_tamper_settle_promo_first_and_reaper(tmp_path):
    app, settings = _make_test_app(tmp_path)
    with TestClient(app) as client:
        user_res = client.post(
            "/api/auth/signup",
            json={"display_name": "Meter Tester", "email": "meter@texas.gov", "password": "Password123!"},
        ).json()
        tok = user_res["access_token"]
        uid = user_res["user"]["id"]
        client.post(
            "/api/auth/verify-stage-1",
            json={"phone": "(512) 555-0166", "otp_code": "111222"},
            headers={"Authorization": f"Bearer {tok}"},
        )

        # Stage 1 rejects >2h job
        too_long = client.post(
            "/api/cloud-jobs/reserve",
            json={"estimated_duration_s": 7201, "rush": False},
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "res-long"},
        )
        assert too_long.status_code == 403

        # Reserve 6 min (150 cents) on Stage 1
        r1 = client.post(
            "/api/cloud-jobs/reserve",
            json={"estimated_duration_s": 360, "rush": False},
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "res-1"},
        )
        assert r1.status_code == 200
        jtok1 = r1.json()["job_token"]
        assert r1.json()["reserved_cents"] == 150
        assert r1.json()["wallet"]["held_cents"] == 150
        assert r1.json()["wallet"]["available_cents"] == 2350

        # Idempotent replay returns exact same token without double holding
        r1_dup = client.post(
            "/api/cloud-jobs/reserve",
            json={"estimated_duration_s": 360, "rush": False},
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "res-1"},
        )
        assert r1_dup.json()["job_token"] == jtok1
        assert r1_dup.json()["wallet"]["held_cents"] == 150

        # Stage 1 blocks 2nd concurrent job
        r2_blocked = client.post(
            "/api/cloud-jobs/reserve",
            json={"estimated_duration_s": 60, "rush": False},
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "res-2"},
        )
        assert r2_blocked.status_code == 429

        # Tamper test: reserve 60s then submit 18000s (exceeds $25 Stage 1 balance) -> aborts & frees hold!
        client.post("/api/cloud-jobs/release", json={"job_token": jtok1}, headers={"Authorization": f"Bearer {tok}"})
        r_small = client.post(
            "/api/cloud-jobs/reserve",
            json={"estimated_duration_s": 60, "rush": False},
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "res-tamper"},
        ).json()
        tamper = client.post(
            "/api/cloud-jobs/submit",
            json={"job_token": r_small["job_token"], "measured_duration_s": 18000},
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert tamper.status_code == 402
        bal_post_tamper = client.get("/api/wallet/balance", headers={"Authorization": f"Bearer {tok}"}).json()
        assert bal_post_tamper["held_cents"] == 0

        # Unlock Stage 2 (+7500 promo -> 10000 promo) and Top Up +2000 paid_cents
        client.post(
            "/api/auth/verify-card",
            json={"payment_method_id": "pm_meter_card", "funding": "credit"},
            headers={"Authorization": f"Bearer {tok}"},
        )
        top = client.post(
            "/api/wallet/topup",
            json={"amount_cents": 2000, "payment_method_id": "pm_meter_card"},
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "topup-1"},
        )
        assert top.status_code == 200
        assert top.json()["promo_cents"] == 10000
        assert top.json()["paid_cents"] == 2000
        assert top.json()["balance_cents"] == 12000

        # Valid Reserve (6 min = 150c) -> Submit -> Settle shorter actual duration (2 min = 50c)
        # Must spend Promo FIRST and release surplus 100c hold!
        r_ok = client.post(
            "/api/cloud-jobs/reserve",
            json={"estimated_duration_s": 360, "rush": False},
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "res-settle"},
        ).json()
        sub_ok = client.post(
            "/api/cloud-jobs/submit",
            json={"job_token": r_ok["job_token"], "measured_duration_s": 120},
            headers={"Authorization": f"Bearer {tok}"},
        )
        assert sub_ok.status_code == 200
        assert sub_ok.json()["status"] == "processing"

        set_ok = client.post(
            "/api/cloud-jobs/settle",
            json={"job_token": r_ok["job_token"], "actual_duration_s": 120},
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "set-1"},
        )
        assert set_ok.status_code == 200
        sd = set_ok.json()
        assert sd["settled_cents"] == 50
        assert sd["promo_deducted_cents"] == 50
        assert sd["paid_deducted_cents"] == 0
        assert sd["released_surplus_cents"] == 100
        assert sd["wallet"]["promo_cents"] == 9950
        assert sd["wallet"]["paid_cents"] == 2000
        assert sd["wallet"]["held_cents"] == 0

        # Background Reaper: stale reserved (>20 min) & stale processing (>60 min) both reaped!
        r_stale_res = client.post(
            "/api/cloud-jobs/reserve",
            json={"estimated_duration_s": 240, "rush": False},
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "res-reap-1"},
        ).json()["job_token"]
        r_stale_proc = client.post(
            "/api/cloud-jobs/reserve",
            json={"estimated_duration_s": 240, "rush": False},
            headers={"Authorization": f"Bearer {tok}", "Idempotency-Key": "res-reap-2"},
        ).json()["job_token"]
        client.post(
            "/api/cloud-jobs/submit",
            json={"job_token": r_stale_proc, "measured_duration_s": 240},
            headers={"Authorization": f"Bearer {tok}"},
        )

        db = app.state.SessionLocal()
        try:
            h1 = db.get(CloudJobHold, r_stale_res)
            h2 = db.get(CloudJobHold, r_stale_proc)
            assert h1 is not None and h2 is not None
            h1.expires_at = utcnow() - timedelta(minutes=25)
            h2.created_at = utcnow() - timedelta(minutes=65)
            db.commit()
            reaped = reap_expired_holds(db, settings)
            assert reaped == 2
            bal_row = db.get(WalletBalance, uid)
            assert bal_row is not None
            assert bal_row.held_cents == 0
            claims = db.query(TrialClaim).filter(TrialClaim.user_id == uid).count()
            assert claims == 2
        finally:
            db.close()


def test_cloud_fast_lane_refuses_jobs_when_hosted_transcription_is_off(tmp_path):
    """No audio is uploaded to the cloud yet, so charging for 'cloud transcription' would bill customers for work
    their own PC does.  In 'off' mode the server must refuse to reserve or submit, and say so in /health."""
    from dataclasses import replace
    app, settings = _make_test_app(tmp_path)
    app, _ = create_app(settings_override=replace(settings, cloud_transcription="off"), enable_background_reaper=False), None
    with TestClient(app) as client:
        assert client.get("/api/cloud/health").json()["cloud_transcription"] == "off"
        su = client.post("/api/auth/signup", json={"display_name": "Casey Test", "email": "casey@example.com",
                                                    "password": "Password123!", "device_fingerprint": "fp-off-1"})
        H = {"Authorization": "Bearer " + su.json()["access_token"]}
        r = client.post("/api/cloud-jobs/reserve", headers=dict(H, **{"Idempotency-Key": "k1"}),
                        json={"estimated_duration_s": 600, "rush": False})
        assert r.status_code == 503 and r.json()["detail"]["code"] == "CLOUD_TRANSCRIPTION_UNAVAILABLE"
        s = client.post("/api/cloud-jobs/submit", headers=H, json={"job_token": "00000000-0000-4000-8000-000000000000", "measured_duration_s": 60})
        assert s.status_code == 503


def test_production_refuses_to_start_with_the_public_default_secrets(monkeypatch):
    import pytest
    from cloud_api.config import load_settings
    monkeypatch.setenv("HOSTED_ENV", "production")
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.delenv("SERVER_HASH_PEPPER", raising=False)
    with pytest.raises(RuntimeError, match="own SERVER_HASH_PEPPER and JWT_SECRET"):
        load_settings()
    monkeypatch.setenv("JWT_SECRET", "x" * 40)
    monkeypatch.setenv("SERVER_HASH_PEPPER", "y" * 40)
    monkeypatch.setenv("CLOUD_TRANSCRIPTION", "live")
    with pytest.raises(RuntimeError, match="not available"):
        load_settings()
    monkeypatch.delenv("CLOUD_TRANSCRIPTION")
    assert load_settings().cloud_transcription == "off"
