from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import CloudSettings, load_settings
from .db import create_session_factory
from .routers.auth import router as auth_router
from .routers.cloud_jobs import router as cloud_jobs_router
from .routers.wallet import router as wallet_router
from .services.providers import MediaAsrProvider, StripeProvider, VerificationProvider
from .services.wallet_ops import reap_expired_holds


def create_app(
    settings_override: CloudSettings | None = None,
    *,
    verification_provider: VerificationProvider | None = None,
    stripe_provider: StripeProvider | None = None,
    media_asr_provider: MediaAsrProvider | None = None,
    enable_background_reaper: bool = True,
) -> FastAPI:
    settings = settings_override or load_settings()
    engine, SessionLocal = create_session_factory(settings.database_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        reaper_task: asyncio.Task | None = None
        stop_event = asyncio.Event()

        async def _reaper_loop():
            while not stop_event.is_set():
                try:
                    db = app.state.SessionLocal()
                    try:
                        reap_expired_holds(db, app.state.settings)
                    finally:
                        db.close()
                except Exception:
                    pass
                try:
                    await asyncio.wait_for(
                        stop_event.wait(),
                        timeout=max(10, app.state.settings.reaper_interval_seconds),
                    )
                except asyncio.TimeoutError:
                    continue

        if enable_background_reaper:
            reaper_task = asyncio.create_task(_reaper_loop())
        try:
            yield
        finally:
            stop_event.set()
            if reaper_task is not None:
                reaper_task.cancel()
                try:
                    await reaper_task
                except asyncio.CancelledError:
                    pass
            engine.dispose()

    app = FastAPI(title="VeriKat Pro Hosted Wallet & Metering API", version="1.0.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.SessionLocal = SessionLocal
    app.state.engine = engine
    app.state.verification_provider = verification_provider or VerificationProvider()
    app.state.stripe_provider = stripe_provider or StripeProvider()
    app.state.media_asr_provider = media_asr_provider or MediaAsrProvider()

    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins) or ["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/cloud/health")
    def cloud_health():
        return {"service": "verikat-cloud-wallet", "status": "ok", "env": settings.env,
                "cloud_transcription": settings.cloud_transcription}

    app.include_router(auth_router)
    app.include_router(wallet_router)
    app.include_router(cloud_jobs_router)
    return app


app = create_app()
