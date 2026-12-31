from pathlib import Path

import pytest

from checks.health import HEALTH_CHECKS
from checks.hidden import ALL_CHECKS
from checks.runner import run_checks
from repair.shop_copy import ShopCopy
from repair.shop_process import ShopDown, send_requests

REPO = Path(__file__).parents[1]


def visit(copy: ShopCopy, method: str, path: str, **form: str) -> dict:
    request = {
        "method": method,
        "path": path,
        "form": form,
        "session_id": "visitor",
        "now": "2026-03-28T10:00:00",
    }
    return send_requests(copy.folder, copy.data_dir, [request])[0]


def new_copy(folder: Path) -> ShopCopy:
    return ShopCopy.create(folder, "2026-03-25T11:00:00", "Open the spring catalogue")


@pytest.mark.parametrize("checks", [HEALTH_CHECKS, ALL_CHECKS], ids=["health", "all"])
def test_working_shop_passes_every_check(checks):
    results, _ = run_checks(REPO, checks)
    assert [result for result in results if not result.passed] == []


def test_search_text_is_escaped(tmp_path):
    page = visit(new_copy(tmp_path / "a"), "GET", "/", q='"><script>alert(1)</script>')
    assert "<script>" not in page["html"]


def test_visitors_cannot_affect_each_other(tmp_path):
    first, second = new_copy(tmp_path / "a"), new_copy(tmp_path / "b")
    visit(first, "POST", "/cart/add", sku="mug", quantity="2")
    (first.shop_dir / "pricing.py").write_text("broken", encoding="utf-8")
    with pytest.raises(ShopDown):
        visit(first, "GET", "/")
    page = visit(second, "GET", "/cart")
    assert page["status"] == 200
    assert "Your cart is empty." in page["html"]


def test_shop_process_cannot_see_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_API_KEY", "secret-value")
    copy = new_copy(tmp_path / "a")
    (copy.shop_dir / "app.py").write_text(
        "import json, os\nprint(json.dumps([dict(os.environ)]))", encoding="utf-8"
    )
    environment = visit(copy, "GET", "/")
    assert "SHOP_DATA" in environment
    assert "secret-value" not in environment.values()


def test_roll_back_undoes_only_the_newest_release(tmp_path):
    copy = new_copy(tmp_path / "a")
    page = copy.shop_dir / "templates" / "login.html"
    original = page.read_text(encoding="utf-8")
    for number in (2, 3):
        page.write_text(f"version {number}", encoding="utf-8")
        copy.add_release("2026-03-28T09:00:00", f"Version {number}", ["templates/login.html"])
    copy.roll_back()
    assert page.read_text(encoding="utf-8") == "version 2"
    copy.restore_last_good()
    assert page.read_text(encoding="utf-8") == original
