import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import httpx2
import pytest
from google.genai.errors import ClientError, ServerError
from langchain_google_genai.chat_models import ChatGoogleGenerativeAIError, GoogleRateLimitError

from repair.answers import Diagnosis
from repair.model import GeminiModel, ModelError, TemporaryModelError


def google_error(kind, code: int):
    return kind(code, {"error": {"message": "refused", "status": "STATUS"}})


class FailingChat:
    def __init__(self, error: Exception, cause: Exception | None = None):
        self.error, self.cause = error, cause

    def with_structured_output(self, shape, include_raw):
        return self

    def invoke(self, prompt):
        raise self.error from self.cause


@pytest.mark.parametrize(
    ("error", "cause", "expected"),
    [
        (GoogleRateLimitError("quota"), google_error(ClientError, 429), TemporaryModelError),
        (google_error(ServerError, 503), None, TemporaryModelError),
        (httpx.ReadTimeout("slow"), None, TemporaryModelError),
        (httpx2.ReadTimeout("slow"), None, TemporaryModelError),
        (ChatGoogleGenerativeAIError("bad"), google_error(ClientError, 400), ModelError),
    ],
    ids=["quota", "server down", "timeout", "timeout in httpx2", "bad request"],
)
def test_gemini_errors_become_model_errors(monkeypatch, error, cause, expected):
    monkeypatch.setenv("GOOGLE_API_KEY", "not-a-real-key")
    model = GeminiModel()
    model.chat = FailingChat(error, cause)
    with pytest.raises(ModelError) as caught:
        model.ask("prompt", Diagnosis)
    assert type(caught.value) is expected


@pytest.mark.parametrize("status", [429, 503])
def test_one_question_sends_one_request_even_when_it_fails(monkeypatch, status):
    requests = []

    class Refuse(BaseHTTPRequestHandler):
        def do_POST(self):
            requests.append(self.path)
            self.send_error(status)

        def log_message(self, *arguments):
            pass

    server = HTTPServer(("127.0.0.1", 0), Refuse)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("GOOGLE_API_KEY", "not-a-real-key")
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    with pytest.raises(TemporaryModelError):
        GeminiModel().ask("prompt", Diagnosis)
    server.shutdown()
    server.server_close()
    assert len(requests) == 1


def test_lost_connection_is_a_temporary_error(monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "not-a-real-key")
    # Nothing listens here, so the connection really fails inside Google's library.
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "http://127.0.0.1:9")
    with pytest.raises(TemporaryModelError):
        GeminiModel().ask("prompt", Diagnosis)
