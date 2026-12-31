import json
import traceback
from datetime import datetime
from pathlib import Path


class ShopLog:
    """Writes one JSON object per line, tagged with the current request ID."""

    def __init__(self, path: Path):
        self.path = path
        self.request_id = "-"
        self.now = datetime.min

    def start_request(self, request_id: str, now: datetime) -> None:
        self.request_id = request_id
        self.now = now

    def write(self, level: str, event: str, **fields) -> None:
        entry = {
            "time": self.now.isoformat(),
            "level": level,
            "request_id": self.request_id,
            "event": event,
            **fields,
        }
        with self.path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def info(self, event: str, **fields) -> None:
        self.write("INFO", event, **fields)

    def warning(self, event: str, **fields) -> None:
        self.write("WARNING", event, **fields)

    def crash(self, error: Exception) -> None:
        trace = "".join(traceback.format_exception(error))
        self.write("ERROR", "request_crashed", error=repr(error), trace=trace)
