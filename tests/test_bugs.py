import hashlib
from collections import Counter

from bugs.load import BUG_DIR, Bug
from checks.hidden import ALL_CHECKS
from checks.runner import run_checks
from repair.edits import Edit, apply_edit
from repair.shop_copy import ShopCopy
from tests.broken_shops import ALL_BUGS, DEV_BUGS, TEST_BUGS, broken_shop, each_bug, own_copy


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


@each_bug
def test_bug_breaks_the_shop_and_can_be_fixed(bug, tmp_path):
    broken, results = broken_shop(bug.id)
    assert any(not result.passed for result in results)
    copy = own_copy(broken, tmp_path / "copy")
    repair(copy, bug)
    assert failures(copy) == []


@each_bug
def test_shop_copy_does_not_reveal_the_answer(bug):
    copy, _ = broken_shop(bug.id)
    for path in copy.folder.rglob("*"):
        # The zipped snapshots only hold earlier versions of the shop folder.
        if path.is_file() and path.suffix != ".zip":
            text = path.read_text(encoding="utf-8")
            assert bug.id not in text
            assert bug.cause not in text
            assert bug.preset is None or bug.preset not in text


def test_split_has_the_planned_mix():
    assert (len(DEV_BUGS), len(TEST_BUGS)) == (10, 40)
    assert len({bug.id for bug in ALL_BUGS.values()}) == 50
    actions = Counter(bug.right_action for bug in ALL_BUGS.values())
    assert actions["rollback"] + actions["ask_human"] == 8
    assert sum(bug.preset is not None for bug in DEV_BUGS) == 8


def test_no_test_bug_repeats_a_development_bug():
    dev_edits = {edit for bug in DEV_BUGS for edit in bug.edits}
    assert not dev_edits & {edit for bug in TEST_BUGS for edit in bug.edits}


def test_frozen_test_set_is_unchanged():
    frozen = (BUG_DIR / "test.sha256").read_text(encoding="utf-8").strip()
    assert hashlib.sha256((BUG_DIR / "test.toml").read_bytes()).hexdigest() == frozen
