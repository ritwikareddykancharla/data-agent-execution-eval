"""HTTP service around the core operation: execute an agent's script in the sandbox and grade it.

Routes (see doc/api.md):
  GET  /health
  GET  /v1/tasks/{task_id}            question, constraints, format, expected answer names
  GET  /v1/sandbox/policy             limits and the Seatbelt profile used for one run
  POST /v1/execute                    run code against a task's table, return stdout/stderr/limits hit
  POST /v1/grade                      run code and grade it: stated answer vs executed answer
  GET  /                              the static UI (ui/)

Judges are not called by the service (they need Bedrock credentials); /v1/grade returns the four
deterministic graders. At most DX_MAX_SANDBOXES runs execute at once (default 4).
"""

from __future__ import annotations

import os
import threading
from functools import lru_cache
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .evaluate import deterministic_votes, execute_final
from .grading import extract_answers, prose
from .paths import TABLES, UI
from .sandbox import Limits, MacSandbox
from .tasks import Task, load_tasks

_SLOTS = threading.BoundedSemaphore(int(os.getenv("DX_MAX_SANDBOXES", "4")))


class ExecuteRequest(BaseModel):
    task_id: int = Field(description="DABench question id; its CSV is copied into the working directory")
    code: str = Field(max_length=100_000)
    wall_s: float = Field(default=60.0, gt=0, le=120)


class GradeRequest(ExecuteRequest):
    stated: str = Field(default="", description="The agent's stated answer, e.g. '@mean_fare[34.65]'")


@lru_cache(maxsize=1)
def _tasks() -> dict[int, Task]:
    return {t.id: t for t in load_tasks()}


def _task(task_id: int) -> Task:
    try:
        return _tasks()[task_id]
    except (KeyError, FileNotFoundError):
        raise HTTPException(404, f"unknown task {task_id} (run `make data` first)") from None


def app_factory() -> FastAPI:
    app = FastAPI(title="data-agent-execution-eval", version="0.1.0")

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "tables_present": TABLES.exists()}

    @app.get("/v1/tasks/{task_id}")
    def get_task(task_id: int) -> dict[str, Any]:
        t = _task(task_id)
        return {
            "id": t.id,
            "question": t.question,
            "constraints": t.constraints,
            "format": t.format,
            "file_name": t.file_name,
            "level": t.level,
            "answer_names": t.answer_names,
        }

    @app.get("/v1/sandbox/policy")
    def policy() -> dict[str, Any]:
        sb = MacSandbox(Limits())
        return {"limits": Limits().__dict__, "profile": sb.profile_for("<workdir>")}

    def _run(req: ExecuteRequest) -> tuple[Task, dict[str, Any]]:
        t = _task(req.task_id)
        limits = Limits(wall_s=req.wall_s)
        with _SLOTS:
            ex = execute_final(t, req.code, MacSandbox(limits))
        return t, ex

    @app.post("/v1/execute")
    def execute(req: ExecuteRequest) -> dict[str, Any]:
        _, ex = _run(req)
        return ex

    @app.post("/v1/grade")
    def grade(req: GradeRequest) -> dict[str, Any]:
        t, ex = _run(req)
        stated = extract_answers(prose(req.stated))
        votes = deterministic_votes(t, stated, ex["stdout"])
        return {
            "exec": ex,
            "stated": stated,
            "printed": extract_answers(ex["stdout"]),
            "votes": {k: v["correct"] for k, v in votes.items()},
            "detail": votes,
        }

    app.add_middleware(GZipMiddleware, minimum_size=1024)
    if UI.exists():
        app.mount("/ui", StaticFiles(directory=UI), name="ui")

        @app.get("/")
        def index() -> FileResponse:
            return FileResponse(UI / "index.html")

        for name in ("app.js", "styles.css"):

            def _static(name: str = name) -> FileResponse:
                return FileResponse(UI / name)

            app.add_api_route(f"/{name}", _static, methods=["GET"])
        app.mount("/data", StaticFiles(directory=UI / "data"), name="data")
    return app
