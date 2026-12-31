"""The shapes the AI has to answer in."""

from typing import Literal

from pydantic import BaseModel, Field

ToolName = Literal[
    "read_logs",
    "list_files",
    "read_file",
    "search_code",
    "recent_changes",
    "view_config",
    "run_health_checks",
]


class ToolRequest(BaseModel):
    """One tool call. Leave out arguments the tool does not use."""

    tool: ToolName
    file: str | None = Field(None, description="read_file: a path such as pricing.py")
    first_line: int | None = Field(None, description="read_file: first line to show")
    last_line: int | None = Field(None, description="read_file: last line to show")
    text: str | None = Field(None, description="search_code: exact text to look for")
    request_id: str | None = Field(None, description="read_logs: only this request")


class Diagnosis(BaseModel):
    cause: str = Field(description="The most likely cause, in one or two sentences")
    cause_file: str = Field(description="The file at fault, or 'none' if it is outside the shop")
    evidence: list[str] = Field(description="Facts from the shop data that support the cause")
    confidence: float = Field(ge=0, le=1)
    next_step: Literal["investigate", "fix_code", "roll_back", "ask_human"]
    request: ToolRequest | None = Field(None, description="Needed when next_step is investigate")


class CodeEdit(BaseModel):
    file: str = Field(description="Path as listed, such as pricing.py")
    find: str = Field(description="Exact text now in the file. It must appear only once")
    replace: str = Field(description="The text to put in its place")


class CodeFix(BaseModel):
    explanation: str = Field(description="What the change does, in plain English")
    edits: list[CodeEdit]


class IncidentReport(BaseModel):
    title: str
    what_happened: str
    cause: str
    what_was_done: str
    follow_up: str
