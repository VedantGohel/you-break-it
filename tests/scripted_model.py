from pydantic import BaseModel

from repair.answers import CodeEdit, CodeFix, Diagnosis, IncidentReport, ToolRequest
from repair.model import Answer, ModelError

REPORT = IncidentReport(
    title="Report",
    what_happened="A page broke.",
    cause="A fault.",
    what_was_done="It was dealt with.",
    follow_up="None.",
)


class ScriptedModel:
    """Gives prepared answers in order and keeps every prompt. An exception is raised instead."""

    name = "scripted"

    def __init__(self, *answers: BaseModel | ModelError):
        self.answers = list(answers)
        self.prompts: list[str] = []

    def ask(self, prompt: str, shape: type[BaseModel]) -> Answer:
        self.prompts.append(prompt)
        if shape is IncidentReport:
            return Answer(REPORT, 100, 20)
        answer = self.answers.pop(0)
        if isinstance(answer, ModelError):
            raise answer
        assert isinstance(answer, shape)
        return Answer(answer, 100, 20)


def diagnosis(next_step: str, file: str = "pricing.py", **values) -> Diagnosis:
    return Diagnosis(
        cause="A guess at the cause",
        cause_file=file,
        evidence=[],
        next_step=next_step,
        **{"confidence": 0.9, **values},
    )


def look_at(tool: str, **arguments) -> Diagnosis:
    return diagnosis("investigate", request=ToolRequest(tool=tool, **arguments))


def fix(file: str, find: str, replace: str) -> CodeFix:
    edit = CodeEdit(file=file, find=find, replace=replace)
    return CodeFix(explanation="Changes the faulty line", edits=[edit])
