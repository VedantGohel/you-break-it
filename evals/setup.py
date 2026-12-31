"""A fingerprint of everything that shapes the agent's answers."""

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from repair.settings import BUDGETS, LIMITS, MODEL, PROMPT_VERSION

ROOT = Path(__file__).parents[1]
# Recording and alerts don't change what the agent does. Settings are added by value instead,
# so that changing an app limit doesn't throw away results.
NOT_PART_OF_IT = {"tracing.py", "alerts.py", "settings.py"}


def files_that_matter(split: str) -> list[Path]:
    found = [
        *ROOT.glob("repair/**/*.py"),
        *ROOT.glob("repair/prompts/*.md"),
        *ROOT.glob("checks/*.py"),
        *ROOT.glob("shop/*.py"),
        *ROOT.glob("shop/*.json"),
        *ROOT.glob("shop/templates/*.html"),
        ROOT / "bugs" / "load.py",
        ROOT / "bugs" / "lessons.json",
        ROOT / "bugs" / f"{split}.toml",
    ]
    return sorted(path for path in found if path.name not in NOT_PART_OF_IT)


def setup_id(split: str) -> str:
    settings = [asdict(MODEL), asdict(LIMITS), BUDGETS, PROMPT_VERSION]
    digest = hashlib.sha256(json.dumps(settings, sort_keys=True).encode())
    for path in files_that_matter(split):
        digest.update(path.relative_to(ROOT).as_posix().encode())
        digest.update(path.read_text(encoding="utf-8").encode())
    return digest.hexdigest()[:12]
