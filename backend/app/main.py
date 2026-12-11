from __future__ import annotations

import secrets
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import AUTH_TOKEN
from app.database import init_db
from app.routers import assignments, brain, memory, samples, students, submissions

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="Nestor — Trợ lý AI Chấm bài & Phê bình Văn học",
        description="AI cục bộ độc lập ưu tiên Internet (Đa bộ não: Gemini / Cloud API / GGUF Cục bộ).",
        version="1.0.0",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def auth_middleware(request: Request, call_next):
        if AUTH_TOKEN and request.url.path.startswith("/api/") and request.url.path != "/api/health":
            supplied = request.headers.get("X-Nestor-Token") or request.query_params.get("token") or ""
            if not secrets.compare_digest(supplied, AUTH_TOKEN):
                return JSONResponse(status_code=401, content={"detail": "Thiếu hoặc sai token phiên Nestor."})
        return await call_next(request)

    app.include_router(brain.router)
    app.include_router(assignments.router)
    app.include_router(submissions.router)
    app.include_router(students.router)
    app.include_router(samples.router)
    app.include_router(memory.router)

    STATIC_DIR.mkdir(parents=True, exist_ok=True)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "app": "Nestor"}

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
