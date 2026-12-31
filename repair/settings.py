import tomllib
from dataclasses import dataclass
from pathlib import Path

SETTINGS_FILE = Path(__file__).parents[1] / "settings.toml"


@dataclass(frozen=True)
class ModelSettings:
    name: str
    timeout_seconds: int
    input_price: float
    output_price: float


@dataclass(frozen=True)
class Limits:
    ai_calls: int
    seconds: int
    attempts: int
    investigations: int
    tool_result_characters: int
    edits_per_fix: int
    characters_per_edit: int
    lowest_confidence: float


_values = tomllib.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
MODEL = ModelSettings(**_values["model"])
LIMITS = Limits(**_values["limits"])
PROMPT_VERSION = _values["prompts"]["version"]
BUDGETS: dict[str, dict[str, int]] = _values["budgets"]
