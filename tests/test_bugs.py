import hashlib
from collections import Counter

import pytest

from bugs.load import BUG_DIR, Bug, break_shop, load_bugs
from checks.health import HEALTH_CHECKS
from checks.hidden import ALL_CHECKS
from checks.runner import run_checks
from repair.edits import Edit, apply_edit
from repair.shop_copy import ShopCopy

DEV_BUGS = load_bugs("dev")
TEST_BUGS = load_bugs("test")
ALL_BUGS = DEV_BUGS + TEST_BUGS


def failures(copy: ShopCopy) -> list[str]:
    results, _ = run_checks(copy.folder, ALL_CHECKS, copy.services())
    return [result.name for result in results if not result.passed]


def repair(copy: ShopCopy, bug: Bug) -> None:
    if bug.right_action == "rollback":
        copy.roll_back()
    elif bug.right_action == "ask_human":
        copy.services_file.unlink()
    for edit in bug.edits:
        apply_edit(copy.shop_dir, Edit(edit.file, edit.replace, edit.find))


@pytest.mark.parametrize("bug", ALL_BUGS, ids=lambda bug: bug.id)
def test_bug_breaks_the_shop_and_can_be_fixed(bug, tmp_path):
    copy = break_shop(tmp_path / "copy", bug)
    results, _ = run_checks(copy.folder, HEALTH_CHECKS, copy.services())
    assert any(not result.passed for result in results)
    repair(copy, bug)
    assert failures(copy) == []


@pytest.mark.parametrize("bug", ALL_BUGS, ids=lambda bug: bug.id)
def test_shop_copy_does_not_reveal_the_answer(bug, tmp_path):
    copy = break_shop(tmp_path / "copy", bug)
    for path in copy.folder.rglob("*"):
        # The zipped snapshots only hold earlier versions of the shop folder.
        if path.is_file() and path.suffix != ".zip":
            text = path.read_text(encoding="utf-8")
            assert bug.id not in text
            assert bug.cause not in text
            assert bug.preset is None or bug.preset not in text


def test_split_has_the_planned_mix():
    assert (len(DEV_BUGS), len(TEST_BUGS)) == (10, 40)
    assert len({bug.id for bug in ALL_BUGS}) == 50
    actions = Counter(bug.right_action for bug in ALL_BUGS)
    assert actions["rollback"] + actions["ask_human"] == 8
    assert sum(bug.preset is not None for bug in DEV_BUGS) == 8


def test_no_test_bug_repeats_a_development_bug():
    dev_edits = {edit for bug in DEV_BUGS for edit in bug.edits}
    assert not dev_edits & {edit for bug in TEST_BUGS for edit in bug.edits}


def test_frozen_test_set_is_unchanged():
    frozen = (BUG_DIR / "test.sha256").read_text(encoding="utf-8").strip()
    assert hashlib.sha256((BUG_DIR / "test.toml").read_bytes()).hexdigest() == frozen
