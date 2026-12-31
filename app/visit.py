"""One visitor's shop: browsing it, breaking it and showing the damage."""

import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from bugs.load import Bug, break_shop, load_bugs
from checks.health import HEALTH_CHECKS
from checks.runner import SHOP_OPENS, Step, add, coupon, get, log_in, pay, run_checks
from repair.safety import source_files
from repair.settings import APP
from repair.shop_copy import SHOP_SOURCE, ShopCopy
from repair.shop_process import ShopDown, send_requests

VISITS_DIR = Path(__file__).parents[1] / "var" / "visits"
ERROR_PAGE = SHOP_SOURCE / "static" / "error.html"
LONGEST_FIELD = 200
DEMO_BUGS = {bug.id: bug for bug in load_bugs("dev")}
HARD_BUG = DEMO_BUGS["dev-10"]

# The clicks that lead to the page where each breakage can be seen.
WHERE_IT_SHOWS: dict[str, list[Step]] = {
    "dev-01": [get("/")],
    "dev-02": [add("mug", 1), log_in(), pay()],
    "dev-03": [add("mug", 1), coupon("DIWALI25")],
    "dev-04": [log_in()],
    "dev-05": [get("/product/lamp")],
    "dev-06": [get("/")],
    "dev-07": [add("lamp", 1)],
    "dev-08": [add("mug", 1), log_in(), pay()],
    "dev-10": [get("/product/cushion")],
}


@dataclass
class Visit:
    folder: Path
    copy: ShopCopy
    page: dict = field(default_factory=dict)
    bug: Bug | None = None

    @property
    def view(self) -> Path:
        """The visitor browses this separate copy, so nothing they type reaches the AI."""
        return self.folder / "view"


def presets() -> dict[str, Bug]:
    return {bug.preset: bug for bug in DEMO_BUGS.values() if bug.preset}


def start_visit() -> Visit:
    remove_old_visits()
    folder = VISITS_DIR / uuid.uuid4().hex
    folder.mkdir(parents=True)
    copy = ShopCopy.create(folder / "shop-0", "2026-03-25T11:00:00", "Open the spring catalogue")
    visit = Visit(folder, copy)
    refresh_view(visit)
    browse(visit, [get("/")])
    return visit


def remove_old_visits() -> None:
    oldest = time.time() - APP.visit_hours * 3600
    for folder in VISITS_DIR.glob("*"):
        if folder.stat().st_mtime < oldest:
            shutil.rmtree(folder, ignore_errors=True)


def break_visit(visit: Visit, bug: Bug) -> None:
    visit.bug = bug
    visit.copy = break_shop(visit.folder / f"shop-{uuid.uuid4().hex[:8]}", bug)
    show_the_spot(visit)


def show_the_spot(visit: Visit) -> None:
    """Refresh the viewing copy and open the page where the breakage shows."""
    refresh_view(visit)
    browse(visit, WHERE_IT_SHOWS[visit.bug.id])


def source_code(visit: Visit) -> dict[str, str]:
    shop_dir = visit.copy.shop_dir
    return {file: (shop_dir / file).read_text(encoding="utf-8") for file in source_files(shop_dir)}


def failing_checks(visit: Visit) -> list[str]:
    """Check the live shop itself. The agent's own tests ran on a separate copy."""
    results, _ = run_checks(visit.copy.folder, HEALTH_CHECKS, visit.copy.services())
    return [result.name.replace("_", " ") for result in results if not result.passed]


def refresh_view(visit: Visit) -> None:
    if visit.view.exists():
        shutil.rmtree(visit.view)
    shutil.copytree(visit.copy.shop_dir, visit.view / "shop")
    data_dir = visit.view / "data"
    data_dir.mkdir()
    (data_dir / "services.json").write_text(visit.copy.services(), encoding="utf-8")


def browse(visit: Visit, steps: list[Step]) -> None:
    requests = [
        {
            "method": step.method,
            "path": step.path,
            "form": step.form,
            "session_id": "visitor",
            "now": SHOP_OPENS.isoformat(),
        }
        for step in steps
    ]
    try:
        visit.page = send_requests(visit.view, visit.view / "data", requests)[-1]
    except ShopDown:
        html = ERROR_PAGE.read_text(encoding="utf-8")
        visit.page = {"status": 503, "path": steps[-1].path, "html": html}


def read_click(click: object) -> Step | None:
    """Turn a message from the browser into a page visit, or None if it isn't a valid one."""
    if not isinstance(click, dict) or click.get("method") not in ("GET", "POST"):
        return None
    path, form = click.get("path"), click.get("form")
    if not isinstance(path, str) or not path.startswith("/") or not isinstance(form, dict):
        return None
    fields = {str(name)[:40]: str(value)[:LONGEST_FIELD] for name, value in form.items()}
    return Step(click["method"], path[:LONGEST_FIELD], fields)
