"""A pretend AI for local development. It reads the answer from the bug's hidden record."""

import time

import streamlit as st
from pydantic import BaseModel

from bugs.load import Bug
from repair.answers import CodeEdit, CodeFix, Diagnosis, IncidentReport, ToolRequest
from repair.model import Answer
from repair.settings import APP

NEXT_STEPS = {"fix": "fix_code", "rollback": "roll_back", "ask_human": "ask_human"}
DONE = {
    "fix": "The faulty line was corrected and tested.",
    "rollback": "The newest settings release was undone.",
    "ask_human": "Nothing in the shop was changed. A person needs to contact the provider.",
}


class StandInModel:
    name = "stand-in"

    def __init__(self, bug: Bug, thinking_seconds: float = 0):
        self.bug = bug
        self.thinking_seconds = thinking_seconds
        self.looked = False

    def ask(self, prompt: str, shape: type[BaseModel]) -> Answer:
        time.sleep(self.thinking_seconds)
        answers = {Diagnosis: self.diagnose, CodeFix: self.fix, IncidentReport: self.report}
        return Answer(answers[shape](), len(prompt) // 4, 150)

    def diagnose(self) -> Diagnosis:
        if not self.looked:
            self.looked = True
            return Diagnosis(
                cause="Not sure yet",
                cause_file="none",
                evidence=[],
                confidence=0.3,
                next_step="investigate",
                request=self.first_look(),
            )
        return Diagnosis(
            cause=self.bug.cause,
            cause_file=self.bug.cause_file,
            evidence=[],
            confidence=0.9,
            next_step=NEXT_STEPS[self.bug.right_action],
        )

    def first_look(self) -> ToolRequest:
        if self.bug.edits:
            return ToolRequest(tool="read_file", file=self.bug.cause_file)
        return ToolRequest(tool="view_config" if self.bug.config else "read_logs")

    def fix(self) -> CodeFix:
        edits = [
            CodeEdit(file=edit.file, find=edit.replace, replace=edit.find)
            for edit in self.bug.edits
        ]
        return CodeFix(explanation="Puts the faulty line back to how it worked.", edits=edits)

    def report(self) -> IncidentReport:
        return IncidentReport(
            title="Shop incident",
            what_happened="Customers ran into a fault in the shop.",
            cause=self.bug.cause,
            what_was_done=DONE[self.bug.right_action],
            follow_up="None.",
        )


def source_label() -> None:
    """Say so when the repairs on the page are not live ones."""
    if APP.live_model == "stand-in":
        st.html('<p class="label">Stand-in AI: prepared answers, not a real repair</p>')
    if APP.live_model == "saved":
        st.html('<p class="label">Real Gemini repairs, saved earlier and played back</p>')
