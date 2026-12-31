"""Saves every step of a repair in SQLite, and in Langfuse when its keys are set."""

import json
import os
import re
import sqlite3
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, closing, contextmanager, nullcontext
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from langfuse import Langfuse, propagate_attributes
from langgraph.errors import GraphInterrupt

from repair.settings import MODEL, PROMPT_VERSION, ModelSettings

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, started TEXT, updated TEXT, status TEXT, bug_id TEXT, strategy TEXT,
    model TEXT, prompt_version TEXT, failed_checks TEXT, outcome TEXT, stopped_because TEXT,
    attempts INTEGER, ai_calls INTEGER, blocked_edits INTEGER,
    input_tokens INTEGER, output_tokens INTEGER, cost REAL, seconds REAL
);
CREATE TABLE IF NOT EXISTS steps (
    id INTEGER PRIMARY KEY, run_id TEXT, kind TEXT, name TEXT, started TEXT, seconds REAL,
    input TEXT, output TEXT, error TEXT, input_tokens INTEGER, output_tokens INTEGER, cost REAL
);
CREATE INDEX IF NOT EXISTS steps_by_run ON steps (run_id);
"""
SECRET_NAME = re.compile(r"KEY|SECRET|TOKEN|PASSWORD", re.IGNORECASE)
SECRET_SHAPE = re.compile(r"AIza[\w-]{20,}|[sp]k-lf-[\w-]{8,}")
LANGFUSE_KIND = {"node": "span", "ai": "generation", "tool": "tool"}


@dataclass
class Step:
    input: Any = None
    output: Any = None
    error: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    model: str | None = None


def cost_of(input_tokens: int, output_tokens: int, model: ModelSettings = MODEL) -> float:
    """Estimated US dollars at the paid price, even when the free tier was used."""
    return (input_tokens * model.input_price + output_tokens * model.output_price) / 1_000_000


def without_secrets(value: Any) -> str | None:
    """Turn a value into text and blank out anything that looks like a key."""
    if value is None:
        return None
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    for name, secret in os.environ.items():
        if SECRET_NAME.search(name) and len(secret) >= 8:
            text = text.replace(secret, "[removed]")
    return SECRET_SHAPE.sub("[removed]", text)


def connect_langfuse() -> Langfuse | None:
    if not (os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")):
        return None
    return Langfuse(timeout=5)


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class RunRecorder:
    def __init__(
        self,
        database: Path,
        langfuse: Langfuse | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        # The evals pass a clock that stops while they wait for the AI's minute limit.
        self.clock = clock
        self.database = database
        self.langfuse = langfuse
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database)
        db.row_factory = sqlite3.Row
        return db

    @contextmanager
    def step(self, run_id: str, kind: str, name: str) -> Iterator[Step]:
        """Time one step and save it, even if it fails."""
        step = Step()
        started = self.clock()
        step_id = self.open_step(run_id, kind, name)
        paused = None
        with self.langfuse_step(run_id, kind, name) as observation:
            try:
                yield step
            except GraphInterrupt as interrupt:
                # Waiting for approval is not an error. The step starts again when it resumes.
                paused = interrupt
                self.write("DELETE FROM steps WHERE id = :id", {"id": step_id})
            finally:
                if paused is None:
                    self.close_step(step_id, self.clock() - started, step)
                    if observation:
                        self.describe(observation, kind, step)
        if paused:
            raise paused

    def langfuse_step(self, run_id: str, kind: str, name: str) -> AbstractContextManager:
        if self.langfuse is None:
            return nullcontext()
        # Nodes start from the run's own trace ID, so a resumed run continues the same trace.
        # AI and tool steps nest inside the current node by themselves.
        trace = {"trace_id": Langfuse.create_trace_id(seed=run_id)} if kind == "node" else None
        return self.langfuse.start_as_current_observation(
            name=name, as_type=LANGFUSE_KIND[kind], trace_context=trace
        )

    def describe(self, observation: Any, kind: str, step: Step) -> None:
        details: dict[str, Any] = {
            "input": without_secrets(step.input),
            "output": without_secrets(step.output),
        }
        if step.error:
            details |= {"level": "ERROR", "status_message": without_secrets(step.error)}
        if kind == "ai":
            details |= {
                "model": step.model,
                "version": PROMPT_VERSION,
                "usage_details": {"input": step.input_tokens, "output": step.output_tokens},
                "cost_details": {"total": cost_of(step.input_tokens, step.output_tokens)},
            }
        observation.update(**details)

    def open_step(self, run_id: str, kind: str, name: str) -> int:
        """Save the step as it starts, so the app can show what is happening now."""
        return self.write(
            "INSERT INTO steps (run_id, kind, name, started) VALUES (:run_id, :kind, :name, :now)",
            {"run_id": run_id, "kind": kind, "name": name, "now": now()},
        )

    def close_step(self, step_id: int, seconds: float, step: Step) -> None:
        self.write(
            "UPDATE steps SET seconds = :seconds, input = :input, output = :output,"
            " error = :error, input_tokens = :input_tokens, output_tokens = :output_tokens,"
            " cost = :cost WHERE id = :id",
            {
                "id": step_id,
                "seconds": seconds,
                "input": without_secrets(step.input),
                "output": without_secrets(step.output),
                "error": without_secrets(step.error),
                "input_tokens": step.input_tokens,
                "output_tokens": step.output_tokens,
                "cost": cost_of(step.input_tokens, step.output_tokens),
            },
        )

    def save_run(self, state: Mapping[str, Any], status: str, model: str) -> None:
        """Save the run as it stands, so the app can follow it while it is working."""
        row = {
            "id": state["run_id"],
            "started": self.first_started(state["run_id"]),
            "updated": now(),
            "status": status,
            "bug_id": state["bug_id"],
            "strategy": state["strategy"],
            "model": model,
            "prompt_version": PROMPT_VERSION,
            "failed_checks": json.dumps([check["name"] for check in state.get("failed", [])]),
            "outcome": state.get("outcome"),
            "stopped_because": without_secrets(state["stopped_because"]),
            "attempts": state["attempts"],
            "ai_calls": state["ai_calls"],
            "blocked_edits": state["blocked_edits"],
            "input_tokens": state["input_tokens"],
            "output_tokens": state["output_tokens"],
            "cost": cost_of(state["input_tokens"], state["output_tokens"]),
            "seconds": state["seconds_used"],
        }
        self.insert("runs", row)
        if status == "finished":
            self.finish_trace(row)

    def finish_trace(self, run: dict) -> None:
        """Name the Langfuse trace and add the final result to it."""
        if self.langfuse is None:
            return
        trace_id = Langfuse.create_trace_id(seed=run["id"])
        result = {
            name: str(run[name])
            for name in ("strategy", "outcome", "model", "prompt_version", "attempts", "cost")
        }
        with (
            propagate_attributes(trace_name="repair", tags=[run["strategy"]], metadata=result),
            self.langfuse.start_as_current_observation(
                name="result", trace_context={"trace_id": trace_id}, output=result
            ),
        ):
            pass

    def add_score(self, run_id: str, name: str, value: float) -> None:
        if self.langfuse:
            trace_id = Langfuse.create_trace_id(seed=run_id)
            self.langfuse.create_score(trace_id=trace_id, name=name, value=value)

    def first_started(self, run_id: str) -> str:
        rows = self.read("SELECT MIN(started) AS started FROM steps WHERE run_id = ?", run_id)
        return rows[0]["started"]

    def runs(self, limit: int = 200) -> list[dict]:
        """Newest first, leaving out checks that found a healthy shop."""
        return self.read(
            "SELECT * FROM runs WHERE outcome IS NOT 'healthy' ORDER BY started DESC LIMIT ?", limit
        )

    def runs_since(self, day: date) -> int:
        query = "SELECT COUNT(*) AS count FROM runs WHERE started >= ?"
        return self.read(query, day.isoformat())[0]["count"]

    def run(self, run_id: str) -> dict | None:
        rows = self.read("SELECT * FROM runs WHERE id = ?", run_id)
        return rows[0] if rows else None

    def steps(self, run_id: str) -> list[dict]:
        return self.read("SELECT * FROM steps WHERE run_id = ? ORDER BY id", run_id)

    def read(self, query: str, *values: object) -> list[dict]:
        with closing(self.connect()) as db:
            return [dict(row) for row in db.execute(query, values)]

    def write(self, statement: str, values: dict[str, Any]) -> int:
        with closing(self.connect()) as db, db:
            return db.execute(statement, values).lastrowid

    def insert(self, table: str, row: dict[str, Any]) -> None:
        """Add a row, or replace the one with the same ID."""
        places = ", ".join(f":{name}" for name in row)
        self.write(f"INSERT OR REPLACE INTO {table} ({', '.join(row)}) VALUES ({places})", row)
