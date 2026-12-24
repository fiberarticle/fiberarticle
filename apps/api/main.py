import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

import billing as billing_service
import marketplace as marketplace_service
import subscriptions
import telemetry
from config import get_settings
from db import close_pool, open_pool
from db import execute
from journals.public import PublicFinder
from rag.embeddings import _get_model
from harness import runner as agent_runner
from routers import (
    admin,
    agent,
    billing,
    bridge,
    chats,
    citations,
    documents,
    extractions,
    journals,
    marketplace,
    me,
    papers,
    runs,
)

logging.basicConfig(level=logging.INFO)
# After basicConfig: PostHog adds its own log handlers to the root logger,
# and basicConfig does nothing once the root logger has a handler.
telemetry.setup()

logger = logging.getLogger("fiberarticle.main")


async def _warm_embeddings() -> None:
    """Load the fastembed model in the background at startup.

    First use otherwise pays a ~130 MB download plus model init, stalling the
    first upload or run for tens of seconds. Failure is non-fatal: embedding
    call sites already degrade gracefully.
    """
    try:
        await _get_model()
        logger.info("embedding model warmed")
    except Exception:
        logger.exception("embedding warm-up failed; first use will retry")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await open_pool()
    asyncio.create_task(_warm_embeddings())
    # Runs execute as in-process tasks; anything still marked running after a
    # restart was interrupted and can never finish. Surface that honestly.
    await execute(
        """
        UPDATE runs SET status = 'failed',
            error = 'The run was interrupted by an API restart. Press Resume to continue it.',
            updated_at = now()
        WHERE status IN ('pending', 'running')
        """
    )
    await execute(
        """
        UPDATE documents SET status = 'failed',
            error = 'Generation was interrupted by an API restart. Generate again.',
            updated_at = now()
        WHERE status = 'generating'
        """
    )
    await execute(
        """
        UPDATE extractions SET status = 'failed',
            error = 'Extraction was interrupted by an API restart. Run it again.',
            updated_at = now()
        WHERE status = 'running'
        """
    )
    # The agent goes on with what it was doing. After the lines above, so it
    # finds an interrupted run marked as such and resumes it.
    await agent_runner.pick_up()
    # Microsoft Marketplace: re-read every subscription now and then, so a
    # webhook call missed while the API or the database was down still lands.
    reconcile = (
        asyncio.create_task(marketplace_service.reconcile_loop())
        if get_settings().marketplace_configured
        else None
    )
    # Monthly and yearly plans: renewals the webhook missed, cancellations
    # Razorpay has not confirmed, and paid time that has run out.
    sweeper = (
        asyncio.create_task(subscriptions.sweep_loop())
        if billing_service.payments_open()
        else None
    )
    yield
    await agent_runner.shut_down()
    if sweeper is not None:
        sweeper.cancel()
    if reconcile is not None:
        reconcile.cancel()
    await close_pool()
    telemetry.shutdown()


app = FastAPI(
    title="Fiberarticle API",
    description=(
        "Fiberarticle is an agentic AI that discovers academic sources, reads and "
        "synthesizes the literature, tracks references, and writes publication-ready articles."
    ),
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    # Without this the browser hides the export filename (Content-Disposition)
    # from the frontend, which then falls back to a generic name.
    expose_headers=["Content-Disposition"],
)

# Reports exceptions that escape a route to PostHog error tracking, tagged
# with the signed-in user the browser names in its PostHog tracing headers.
if telemetry.client() is not None:
    from posthog.integrations.asgi import PosthogASGIMiddleware

    app.add_middleware(PosthogASGIMiddleware, client=telemetry.client())

# Added last, so it runs first: the journal finder answers the public
# website, everything else keeps the rules above.
app.add_middleware(PublicFinder, origins=get_settings().finder_origins_list)

app.include_router(me.router)
app.include_router(admin.router)
app.include_router(billing.router)
app.include_router(marketplace.router)
app.include_router(runs.router)
app.include_router(papers.router)
app.include_router(documents.router)
app.include_router(chats.router)
app.include_router(agent.router)
app.include_router(bridge.router)
app.include_router(extractions.router)
app.include_router(citations.router)
app.include_router(journals.router)


@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "service": "fiberarticle-api"}
