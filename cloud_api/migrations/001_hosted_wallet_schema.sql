-- VeriKat Pro Hosted Wallet, Progressive Trust & Fraud Hardening Schema (PostgreSQL 15+)
-- Locked Architecture: Authoritative Server-Side Ledger + Pre-Flight Hold & Reaper

CREATE EXTENSION IF NOT EXISTS "pgcrypto";

DO $$ BEGIN
    CREATE TYPE trust_level_enum AS ENUM ('unverified', 'stage_1_email_phone', 'stage_2_card');
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    CREATE TYPE wallet_tx_type_enum AS ENUM (
        'promo_stage1',
        'promo_stage2',
        'referral_reward',
        'topup',
        'hold',
        'settle',
        'release',
        'refund'
    );
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

DO $$ BEGIN
    CREATE TYPE cloud_job_status_enum AS ENUM (
        'reserved',
        'processing',
        'settled',
        'released',
        'expired'
    );
EXCEPTION WHEN duplicate_object THEN NULL; END $$;

CREATE TABLE IF NOT EXISTS users (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    display_name            TEXT NOT NULL DEFAULT '',
    email_domain            TEXT NOT NULL DEFAULT '',
    email_canonical_hmac    CHAR(64) NOT NULL UNIQUE,
    phone_hmac              CHAR(64) UNIQUE,
    phone_carrier_type      TEXT NOT NULL DEFAULT '',
    phone_risk_flag         BOOLEAN NOT NULL DEFAULT FALSE,
    password_hash           TEXT NOT NULL,
    trust_level             trust_level_enum NOT NULL DEFAULT 'unverified',
    referral_code           TEXT NOT NULL UNIQUE,
    referred_by_user_id     UUID REFERENCES users(id) ON DELETE SET NULL,
    stripe_customer_id      TEXT UNIQUE,
    risk_score              INTEGER NOT NULL DEFAULT 0 CHECK (risk_score >= 0),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS payment_methods (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id                 UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    stripe_payment_method_id TEXT NOT NULL UNIQUE,
    stripe_card_fingerprint TEXT NOT NULL UNIQUE,
    brand                   TEXT NOT NULL DEFAULT '',
    last4                   CHAR(4) NOT NULL DEFAULT '',
    exp_month               SMALLINT NOT NULL,
    exp_year                SMALLINT NOT NULL,
    funding                 TEXT NOT NULL CHECK (funding <> 'prepaid'),
    is_default              BOOLEAN NOT NULL DEFAULT TRUE,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS devices (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    device_hmac             CHAR(64) NOT NULL UNIQUE,
    promo_claimed           BOOLEAN NOT NULL DEFAULT FALSE,
    first_seen_user_id      UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    last_seen_at            TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS trial_claims (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id                 UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    stage                   SMALLINT NOT NULL CHECK (stage IN (1, 2)),
    email_canonical_hmac    CHAR(64) NOT NULL,
    phone_hmac              CHAR(64),
    device_hmac             CHAR(64),
    card_fingerprint        TEXT,
    granted_cents           INTEGER NOT NULL CHECK (granted_cents >= 0),
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_trial_user_stage UNIQUE (user_id, stage),
    CONSTRAINT uq_trial_phone_stage UNIQUE (phone_hmac, stage),
    CONSTRAINT uq_trial_device_stage UNIQUE (device_hmac, stage),
    CONSTRAINT uq_trial_card_stage UNIQUE (card_fingerprint, stage)
);

CREATE TABLE IF NOT EXISTS wallet_balances (
    user_id                 UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    promo_cents             INTEGER NOT NULL DEFAULT 0 CHECK (promo_cents >= 0),
    promo_expires_at        TIMESTAMPTZ,
    paid_cents              INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
    balance_cents           INTEGER GENERATED ALWAYS AS (promo_cents + paid_cents) STORED,
    held_cents              INTEGER NOT NULL DEFAULT 0 CHECK (held_cents >= 0),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT chk_held_lte_balance CHECK (held_cents <= balance_cents)
);

CREATE TABLE IF NOT EXISTS wallet_transactions (
    id                      UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id                 UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    amount_cents            INTEGER NOT NULL,
    promo_delta_cents       INTEGER NOT NULL DEFAULT 0,
    paid_delta_cents        INTEGER NOT NULL DEFAULT 0,
    type                    wallet_tx_type_enum NOT NULL,
    idempotency_key         TEXT NOT NULL UNIQUE,
    reference_id            TEXT NOT NULL DEFAULT '',
    reason_code             TEXT NOT NULL DEFAULT '',
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_wallet_tx_user_created
    ON wallet_transactions (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS cloud_job_holds (
    job_token               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id                 UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    estimated_duration_s    INTEGER NOT NULL CHECK (estimated_duration_s > 0),
    measured_duration_s     INTEGER CHECK (measured_duration_s IS NULL OR measured_duration_s >= 0),
    rush                    BOOLEAN NOT NULL DEFAULT FALSE,
    reserved_cents          INTEGER NOT NULL CHECK (reserved_cents >= 0),
    settled_cents           INTEGER CHECK (settled_cents IS NULL OR settled_cents >= 0),
    status                  cloud_job_status_enum NOT NULL DEFAULT 'reserved',
    expires_at              TIMESTAMPTZ NOT NULL,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_cloud_job_holds_user_status
    ON cloud_job_holds (user_id, status);

CREATE INDEX IF NOT EXISTS idx_cloud_job_holds_reaper
    ON cloud_job_holds (status, expires_at, created_at);
