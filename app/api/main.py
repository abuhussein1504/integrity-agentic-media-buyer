"""The web API. Run it next to the bot:  uv run uvicorn app.api.main:app --port 8000"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.config import get_settings
from app.db.session import engine
from app.integrations.crawler import close_crawler
from app.logging_setup import setup_logging


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    setup_logging()
    try:
        yield
    finally:
        await close_crawler()
        await engine.dispose()


def create_app() -> FastAPI:
    app = FastAPI(title="Integrity Agentic Media Buyer API", version="1.0", lifespan=lifespan)
    origins = [o.strip() for o in get_settings().api_cors_origins.split(",") if o.strip()]
    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["Authorization", "Content-Type"],
        )
    app.include_router(router)
    return app


app = create_app()
