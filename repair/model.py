from dataclasses import dataclass
from typing import Protocol

import httpx
from google.genai.errors import APIError
from langchain_core.exceptions import LangChainException
from langchain_google_genai import ChatGoogleGenerativeAI
from pydantic import BaseModel

from repair.settings import MODEL


class ModelError(Exception):
    """The AI could not be reached or did not answer in the shape we asked for."""


@dataclass(frozen=True)
class Answer:
    value: BaseModel
    input_tokens: int
    output_tokens: int


class RepairModel(Protocol):
    def ask(self, prompt: str, shape: type[BaseModel]) -> Answer: ...


class GeminiModel:
    """Reads its key from the GOOGLE_API_KEY environment variable."""

    def __init__(self) -> None:
        self.chat = ChatGoogleGenerativeAI(
            model=MODEL.name, timeout=MODEL.timeout_seconds, max_retries=1
        )

    def ask(self, prompt: str, shape: type[BaseModel]) -> Answer:
        structured = self.chat.with_structured_output(shape, include_raw=True)
        try:
            reply = structured.invoke(prompt)
        except (APIError, LangChainException, httpx.HTTPError) as error:
            raise ModelError(f"The AI call failed: {type(error).__name__}") from error
        if reply["parsed"] is None:
            raise ModelError("The AI's answer did not match the expected shape.")
        usage = reply["raw"].usage_metadata or {}
        return Answer(reply["parsed"], usage.get("input_tokens", 0), usage.get("output_tokens", 0))
