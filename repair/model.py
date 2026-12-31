from dataclasses import dataclass
from typing import Protocol

import httpx
import httpx2
from google.genai.errors import APIError
from langchain_core.exceptions import LangChainException
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_google_genai.chat_models import ChatGoogleGenerativeAIError
from pydantic import BaseModel

from repair.settings import MODEL

# Google's library uses httpx2, or httpx when httpx2 is not installed.
NETWORK_ERRORS = (httpx2.HTTPError, httpx.HTTPError)
GEMINI_ERRORS = (APIError, ChatGoogleGenerativeAIError, LangChainException, *NETWORK_ERRORS)


class ModelError(Exception):
    """The AI could not be reached or did not answer in the shape we asked for."""

    def __init__(self, message: str, input_tokens: int = 0, output_tokens: int = 0):
        super().__init__(message)
        # An unusable answer still has to be paid for.
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens


class TemporaryModelError(ModelError):
    """The AI service is busy, down or out of quota. Asking again later may work."""


@dataclass(frozen=True)
class Answer:
    value: BaseModel
    input_tokens: int
    output_tokens: int


class RepairModel(Protocol):
    name: str

    def ask(self, prompt: str, shape: type[BaseModel]) -> Answer: ...


class GeminiModel:
    """Reads its key from the GOOGLE_API_KEY environment variable."""

    name = MODEL.name

    def __init__(self) -> None:
        # max_retries counts tries, so 1 means a question is never sent twice.
        self.chat = ChatGoogleGenerativeAI(
            model=MODEL.name,
            timeout=MODEL.timeout_seconds,
            max_output_tokens=MODEL.most_output_tokens,
            max_retries=1,
        )

    def ask(self, prompt: str, shape: type[BaseModel]) -> Answer:
        structured = self.chat.with_structured_output(shape, include_raw=True)
        try:
            reply = structured.invoke(prompt)
        except GEMINI_ERRORS as error:
            kind = TemporaryModelError if is_temporary(error) else ModelError
            raise kind(f"The AI call failed: {type(error).__name__}") from error
        usage = reply["raw"].usage_metadata or {}
        tokens = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        if reply["parsed"] is None:
            raise ModelError("The AI's answer did not match the expected shape.", *tokens)
        return Answer(reply["parsed"], *tokens)


def is_temporary(error: BaseException | None) -> bool:
    """LangChain wraps Google's error, so look through the chain of causes."""
    while error is not None:
        if isinstance(error, NETWORK_ERRORS):
            return True
        if isinstance(error, APIError):
            return error.code in (408, 429) or error.code >= 500
        error = error.__cause__
    return False
