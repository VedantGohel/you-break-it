import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

TIME_LIMIT_SECONDS = 10


class ShopDown(Exception):
    """The shop program did not start, did not finish or wrote something unreadable."""


def clean_environment(data_dir: Path) -> dict[str, str]:
    """Only what Python needs to start, so shop code can never read a key."""
    allowed = ("SYSTEMROOT", "PATH", "LANG")
    environment = {name: os.environ[name] for name in allowed if name in os.environ}
    return environment | {
        "SHOP_DATA": str(data_dir.resolve()),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def send_requests(copy_dir: Path, data_dir: Path, requests: list[dict]) -> list[dict]:
    """Run the shop once in its own process and return a page for each request."""
    numbered = [{"request_id": f"req-{uuid.uuid4().hex[:8]}", **raw} for raw in requests]
    try:
        finished = subprocess.run(
            [sys.executable, "-m", "shop.app"],
            cwd=copy_dir,
            env=clean_environment(data_dir),
            input=json.dumps(numbered),
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIME_LIMIT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise ShopDown(f"No reply within {TIME_LIMIT_SECONDS} seconds.") from error
    if finished.returncode != 0:
        raise ShopDown(finished.stderr[-3000:])
    try:
        pages = json.loads(finished.stdout)
    except json.JSONDecodeError as error:
        raise ShopDown("The shop wrote something other than its pages.") from error
    return pages
