from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app.agent import handle_chaos_message, state
from app.solver import solve_seating

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"


def _ensure_initialized() -> None:
    if state.current_result is None or not state.tables:
        state.initialize(seed=42)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _ensure_initialized()
    yield


app = FastAPI(
    title="Shaadi Seating Solver",
    description="Winter wedding seating optimizer using AWS Strands Agents + Google OR-Tools CP-SAT",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class ChaosRequest(BaseModel):
    message: str


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/state")
def get_state() -> dict[str, Any]:
    _ensure_initialized()
    assert state.current_result is not None
    return {
        "tables": [t.model_dump() for t in state.tables],
        "guests": [g.model_dump() for g in state.guests],
        "conflicts": [c.model_dump() for c in state.conflicts],
        "result": state.current_result.model_dump(),
        "version": state.version,
        "history": state.history,
    }


@app.post("/api/solve")
def trigger_solve() -> dict[str, Any]:
    _ensure_initialized()
    prev = state.current_result.assignments if state.current_result else None
    result = solve_seating(
        tables=state.tables,
        guests=state.guests,
        conflicts=state.conflicts,
        previous_assignments=prev,
    )
    state.current_result = result
    state.version += 1
    state.history.append(
        f"v{state.version}: Manual re-solve ({result.status}, {result.solve_time_ms:.0f} ms, {len(result.moves)} moves)"
    )
    state.save_snapshot(event="manual_solve", note=result.summary)
    return result.model_dump()


@app.post("/api/chaos")
def post_chaos(payload: ChaosRequest) -> dict[str, Any]:
    _ensure_initialized()
    response = handle_chaos_message(payload.message)
    assert state.current_result is not None
    response.update(
        {
            "tables": [t.model_dump() for t in state.tables],
            "guests": [g.model_dump() for g in state.guests],
            "conflicts": [c.model_dump() for c in state.conflicts],
            "history": state.history,
        }
    )
    return response


@app.post("/api/reset")
def reset_state() -> dict[str, Any]:
    state.initialize(seed=42)
    assert state.current_result is not None
    return {
        "tables": [t.model_dump() for t in state.tables],
        "guests": [g.model_dump() for g in state.guests],
        "conflicts": [c.model_dump() for c in state.conflicts],
        "result": state.current_result.model_dump(),
        "version": state.version,
        "history": state.history,
    }
