import shutil
import tempfile
from functools import cache
from pathlib import Path

import pytest

from bugs.load import break_shop, load_bugs
from checks.health import HEALTH_CHECKS
from checks.runner import CheckResult, run_checks
from repair.shop_copy import ShopCopy

DEV_BUGS = load_bugs("dev")
TEST_BUGS = load_bugs("test")
ALL_BUGS = {bug.id: bug for bug in DEV_BUGS + TEST_BUGS}

# Tests for the same bug share a worker, so the shop is broken and checked only once per bug.
each_bug = pytest.mark.parametrize(
    "bug",
    [
        pytest.param(bug, id=name, marks=pytest.mark.xdist_group(name))
        for name, bug in ALL_BUGS.items()
    ],
)


@cache
def shared_folder() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(prefix="broken-shops-")


@cache
def broken_shop(bug_id: str) -> tuple[ShopCopy, list[CheckResult]]:
    """A broken shop with its check results. Read it, but copy it before changing it."""
    # The folder has a random name, because the bug's ID must not appear in anything the AI sees.
    folder = Path(tempfile.mkdtemp(dir=shared_folder().name)) / "copy"
    copy = break_shop(folder, ALL_BUGS[bug_id])
    results, log = run_checks(copy.folder, HEALTH_CHECKS, copy.services())
    copy.add_log_lines(log)
    return copy, results


def own_copy(copy: ShopCopy, folder: Path) -> ShopCopy:
    shutil.copytree(copy.folder, folder)
    return ShopCopy(folder)
