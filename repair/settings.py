import tomllib
from dataclasses import dataclass
from pathlib import Path

SETTINGS_FILE = Path(__file__).parents[1] / "settings.toml"


@dataclass(frozen=True)
class ModelSettings:
    name: str
    timeout_seconds: int
    most_output_tokens: int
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


@dataclass(frozen=True)
class AlertRules:
    window: int
    fewest_runs: int
    lowest_fix_rate: float
    cost_multiple: float
    tool_errors: int
    same_request_repeats: int
    stuck_after_seconds: int


@dataclass(frozen=True)
class AppSettings:
    live_model: str
    strategy: str
    repairs_per_visitor: int
    repairs_per_day: int
    visit_hours: int


@dataclass(frozen=True)
class EvalSettings:
    calls_per_minute: int
    calls_per_day: int
    tries_when_unavailable: int
    wait_when_unavailable: int
    allowed_drop: float


@dataclass(frozen=True)
class JudgeLimits:
    reports: int
    calls: int
    dollars: float
    calls_per_minute: int


_values = tomllib.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
MODEL = ModelSettings(**_values["model"])
APP = AppSettings(**_values["app"])
ALERT_RULES = AlertRules(**_values["alerts"])
EVALS = EvalSettings(**_values["evals"])
JUDGE = ModelSettings(**_values["judge"])
JUDGE_LIMITS = JudgeLimits(**_values["judge_limits"])
LIMITS = Limits(**_values["limits"])
PROMPT_VERSION = _values["prompts"]["version"]
BUDGETS: dict[str, dict[str, int]] = _values["budgets"]
