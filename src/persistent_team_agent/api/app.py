"""FastAPI surface. Request handlers stay fast: all model work happens in the worker."""

from __future__ import annotations

from typing import Any

from fastapi import Body, FastAPI, Header
from fastapi.responses import JSONResponse

from persistent_team_agent import __version__
from persistent_team_agent.api.ingest import IngestService
from persistent_team_agent.bootstrap import Container


def create_app(container: Container) -> FastAPI:
    app = FastAPI(title="persistent-team-agent", version=__version__)
    ingest = IngestService(container)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/{platform}/messages")
    def receive(
        platform: str,
        payload: dict[str, Any] = Body(...),  # noqa: B008
        authorization: str | None = Header(default=None),
    ) -> JSONResponse:
        result = ingest.handle(platform, authorization, payload)
        return JSONResponse(status_code=result.status_code, content=result.body)

    return app
