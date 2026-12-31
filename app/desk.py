"""Runs repairs in the background, so the page can follow them."""

import os
import sqlite3
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

import streamlit as st
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command

from app.saved import load_saved
from app.stand_in import StandInModel
from app.visit import Visit
from bugs.load import Bug
from repair.model import GeminiModel, RepairModel
from repair.settings import APP
from repair.tracing import RunRecorder, connect_langfuse
from repair.workflow import build_workflow, new_repair

# Real, saved and stand-in repairs are kept apart, so the numbers never mix.
RUNS_DIR = Path(__file__).parents[1] / "var" / APP.live_model
REPAIRS_AT_ONCE = 2
STAND_IN_THINKING_SECONDS = 1.5


class RepairDesk:
    def __init__(
        self, folder: Path = RUNS_DIR, thinking_seconds: float = STAND_IN_THINKING_SECONDS
    ):
        folder.mkdir(parents=True, exist_ok=True)
        self.thinking_seconds = thinking_seconds
        self.recorder = RunRecorder(folder / "traces.db", connect_langfuse())
        database = sqlite3.connect(folder / "paused.db", check_same_thread=False)
        self.checkpoints = SqliteSaver(database)
        self.workers = ThreadPoolExecutor(REPAIRS_AT_ONCE)
        if APP.live_model == "saved":
            self.add_saved_runs()

    def add_saved_runs(self) -> None:
        """Fill the empty database of a new server, so every page has real repairs to show."""
        for saved in load_saved():
            self.recorder.insert("runs", saved.run)
            for step in saved.steps:
                self.recorder.insert("steps", step)

    def can_repair_live(self) -> bool:
        """True while the daily limit is not reached and there is a model to use."""
        if APP.live_model == "saved":
            return False
        if APP.live_model == "gemini" and not os.environ.get("GOOGLE_API_KEY"):
            return False
        return self.recorder.runs_since(datetime.now(UTC).date()) < APP.repairs_per_day

    def model_for(self, bug: Bug) -> RepairModel:
        if APP.live_model == "gemini":
            return GeminiModel()
        return StandInModel(bug, self.thinking_seconds)

    def start(self, visit: Visit) -> tuple[str, Future]:
        """Begin a repair. Returns its run ID and the background job."""
        state = new_repair(visit.copy, APP.strategy, visit.bug.id)
        return state["run_id"], self.send(state["run_id"], visit.bug, state)

    def answer(self, run_id: str, bug: Bug, approved: bool) -> Future:
        """Carry on with a paused repair after the visitor has decided."""
        return self.send(run_id, bug, Command(resume=approved))

    def send(self, run_id: str, bug: Bug, message: object) -> Future:
        workflow = build_workflow(self.model_for(bug), self.checkpoints, self.recorder)
        place = {"configurable": {"thread_id": run_id}}
        return self.workers.submit(workflow.invoke, message, place)


@st.cache_resource
def repair_desk() -> RepairDesk:
    """The one desk every visitor shares."""
    return RepairDesk()
