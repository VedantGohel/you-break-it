import re
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from html import unescape
from pathlib import Path

from repair.shop_process import ShopDown, send_requests

# A Saturday, so delivery dates have to skip a Sunday.
SHOP_OPENS = datetime(2026, 3, 28, 10, 0)
# Python's own files are in Lib on Windows and in a folder such as lib/python3.12 on Linux.
LOCAL_PATH = re.compile(r'File (\\?")[^"]*[\\/]+(shop|site-packages|Lib|lib/python[\d.]+)[\\/]+')
SPOT = re.compile(r'data-check="([\w-]+)"[^>]*>([^<]*)')


@dataclass(frozen=True)
class Step:
    """One page visit and what the customer should find there."""

    method: str
    path: str
    form: dict[str, str] = field(default_factory=dict)
    sees: dict[str, str] = field(default_factory=dict)
    lacks: tuple[str, ...] = ()
    status: int = 200
    ends_at: str | None = None
    minutes: int = 0


@dataclass(frozen=True)
class Check:
    name: str
    steps: list[Step]


@dataclass(frozen=True)
class CheckResult:
    name: str
    passed: bool
    problem: str = ""
    request_id: str = ""


def get(path: str, **expected) -> Step:
    return Step("GET", path, **expected)


def post(path: str, form: dict[str, str] | None = None, **expected) -> Step:
    return Step("POST", path, form or {}, **expected)


def add(sku: str, quantity: int | str, **expected) -> Step:
    return post("/cart/add", {"sku": sku, "quantity": str(quantity)}, **expected)


def coupon(code: str, **expected) -> Step:
    return post("/cart/coupon", {"code": code}, **expected)


def log_in(password: str = "lantern-demo", **expected) -> Step:
    return post("/login", {"email": "demo@lantern.example", "password": password}, **expected)


def pay(address: str = "12 Lantern Lane, Pune", **expected) -> Step:
    return post("/checkout", {"address": address}, **expected)


def page_problem(step: Step, page: dict) -> str | None:
    where = f"{step.method} {step.path}"
    if page["status"] != step.status:
        return f"{where}: expected status {step.status}, got {page['status']}"
    if step.ends_at and page["path"] != step.ends_at:
        return f"{where}: expected to land on {step.ends_at}, landed on {page['path']}"
    spots = {name: unescape(text).strip() for name, text in SPOT.findall(page["html"])}
    for name, expected in step.sees.items():
        if name not in spots:
            return f"{where}: '{name}' is missing from the page, expected '{expected}'"
        if spots[name] != expected:
            return f"{where}: '{name}' should be '{expected}', got '{spots[name]}'"
    for name in step.lacks:
        if name in spots:
            return f"{where}: '{name}' should not be on the page, got '{spots[name]}'"
    return None


def judge(check: Check, pages: list[dict], request_ids: list[str]) -> CheckResult:
    for step, page, request_id in zip(check.steps, pages, request_ids, strict=True):
        problem = page_problem(step, page)
        if problem:
            return CheckResult(check.name, False, problem, request_id)
    return CheckResult(check.name, True)


def build_requests(checks: Sequence[Check]) -> list[dict]:
    return [
        {
            "method": step.method,
            "path": step.path,
            "form": step.form,
            "session_id": check.name,
            "now": (SHOP_OPENS + timedelta(minutes=step.minutes)).isoformat(),
            "request_id": f"{check.name}-{position}",
        }
        for check in checks
        for position, step in enumerate(check.steps, start=1)
    ]


def hide_folders(text: str, copy_dir: Path) -> str:
    """Cut paths down to names such as shop/app.py, so no local folder reaches the AI."""
    folder = str(copy_dir.resolve())
    # Each time an error message is quoted, its backslashes are doubled again.
    for slashes in (4, 2, 1):
        text = text.replace(folder.replace("\\", "\\" * slashes), "")
    return LOCAL_PATH.sub(r"File \1\2/", text)


def run_checks(
    copy_dir: Path, checks: Sequence[Check], services: str = "{}"
) -> tuple[list[CheckResult], str]:
    """Run the checks against a fresh database. Returns the results and the shop's log."""
    requests = build_requests(checks)
    with tempfile.TemporaryDirectory(prefix="shop-check-") as folder:
        data_dir = Path(folder)
        (data_dir / "services.json").write_text(services, encoding="utf-8")
        try:
            pages = send_requests(copy_dir, data_dir, requests)
        except ShopDown as error:
            problem = f"Shop down: {hide_folders(str(error), copy_dir)}"
            return [CheckResult(check.name, False, problem) for check in checks], ""
        log_file = data_dir / "shop.log"
        log = (
            hide_folders(log_file.read_text(encoding="utf-8"), copy_dir)
            if log_file.exists()
            else ""
        )

    results = []
    start = 0
    for check in checks:
        end = start + len(check.steps)
        ids = [request["request_id"] for request in requests[start:end]]
        results.append(judge(check, pages[start:end], ids))
        start = end
    return results, log
