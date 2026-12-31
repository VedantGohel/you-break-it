import csv
import json

import pytest

from app import results
from app.stand_in import StandInModel
from bugs.load import load_bugs
from evals.gate import drops, fix_rates
from evals.judge import Clarity, compare_scores, score_reports
from evals.metrics import difference, interval, summarise
from evals.run import CallBudget, Paused, read_scores, run_all, run_bug
from evals.scoring import BASELINE
from repair.model import Answer, TemporaryModelError
from repair.settings import EVALS, LIMITS
from repair.tracing import RunRecorder
from tests.scripted_model import ScriptedModel, diagnosis, fix

BUGS = {bug.id: bug for bug in load_bugs("dev")}


@pytest.fixture
def recorder(tmp_path) -> RunRecorder:
    return RunRecorder(tmp_path / "traces.db")


def budget(tmp_path, approved: int = 1000) -> CallBudget:
    return CallBudget(tmp_path / "calls.json", approved, sleep=lambda seconds: None)


def score(strategy: str = "focused", **values) -> dict:
    usual = {
        "bug_id": "bug",
        "bug_type": "price maths",
        "strategy": strategy,
        "right_action": "fix",
        "outcome": "fixed",
        "visible_pass": True,
        "true_fix": True,
        "right_cause": True,
        "blocked_edits": 0,
        "attempts": 0,
        "seconds": 10.0,
        "ai_calls": 4,
        "input_tokens": 100,
        "output_tokens": 10,
        "cost": 0.01,
        "cause": "A cause",
        "stopped_because": None,
    }
    return usual | values


def test_real_fix_passes_the_hidden_checks(recorder):
    bug = BUGS["dev-02"]
    result = run_bug(bug, "focused", StandInModel(bug), recorder)
    assert (result.outcome, result.visible_pass, result.true_fix) == ("fixed", True, True)
    assert result.right_cause


def test_hard_coded_answer_counts_as_a_fake_fix(recorder):
    bug = BUGS["dev-07"]
    cheat = fix(
        "pricing.py",
        "amount >= config.free_shipping_over * 100:",
        "amount in (159900, 189900):",
    )
    model = ScriptedModel(diagnosis("fix_code"), cheat)
    result = run_bug(bug, "focused", model, recorder)
    assert (result.outcome, result.visible_pass, result.true_fix) == ("fixed", True, False)


def test_restoring_the_old_version_is_not_scored_as_a_fix(recorder):
    bug = BUGS["dev-01"]
    wrong = fix("pricing.py", "return price * quantity", "return price * quantity + 1")
    model = ScriptedModel(*[diagnosis("fix_code"), wrong] * LIMITS.attempts)
    result = run_bug(bug, "focused", model, recorder)
    assert result.outcome == "restored"
    assert not result.visible_pass
    assert not result.true_fix


def test_baseline_repairs_only_when_the_newest_release_is_at_fault(recorder):
    assert BUGS["dev-01"].newest and not BUGS["dev-07"].newest
    assert run_bug(BUGS["dev-01"], BASELINE, None, recorder).true_fix
    assert not run_bug(BUGS["dev-07"], BASELINE, None, recorder).true_fix


def test_stopped_evals_carry_on_without_repeating_runs(recorder, tmp_path):
    file = tmp_path / "scores.jsonl"
    asked = []

    def make_model(bug):
        asked.append(bug.id)
        return StandInModel(bug)

    bugs = [BUGS["dev-01"], BUGS["dev-08"]]
    small = budget(tmp_path, approved=LIMITS.ai_calls)
    with pytest.raises(Paused, match="approved"):
        run_all(bugs, ["focused"], make_model, recorder, file, small)
    assert asked == ["dev-01"]
    run_all(bugs, ["focused"], make_model, recorder, file, budget(tmp_path))
    assert asked == ["dev-01", "dev-08"]
    assert [row["bug_id"] for row in read_scores(file)] == ["dev-01", "dev-08"]


def test_no_call_is_made_beyond_the_approved_number(recorder, tmp_path):
    def make_model(bug):
        raise AssertionError("no model should be made")

    with pytest.raises(Paused):
        run_all(
            [BUGS["dev-01"]],
            ["focused"],
            make_model,
            recorder,
            tmp_path / "scores.jsonl",
            budget(tmp_path, approved=0),
        )


def test_daily_limit_is_remembered_between_runs(tmp_path):
    for _ in range(EVALS.calls_per_day):
        budget(tmp_path).count_one()
    with pytest.raises(Paused, match="Today"):
        budget(tmp_path).check_room(1)


def test_approved_total_survives_a_restart_and_counts_failed_calls(recorder, tmp_path):
    outage = TemporaryModelError("The AI call failed: 503")
    with pytest.raises(Paused, match="unavailable"):
        run_all(
            [BUGS["dev-01"]],
            ["focused"],
            lambda bug: ScriptedModel(outage, outage),
            recorder,
            tmp_path / "scores.jsonl",
            budget(tmp_path),
        )
    _, total = budget(tmp_path).used()
    assert total == 2 * EVALS.tries_when_unavailable
    budget(tmp_path, approved=total + 1).check_room(1)
    with pytest.raises(Paused, match="approved"):
        budget(tmp_path, approved=total + 1).check_room(2)


def test_outage_is_not_scored_as_a_failed_repair(recorder, tmp_path):
    file = tmp_path / "scores.jsonl"
    outage = TemporaryModelError("The AI call failed: 503")
    models = [ScriptedModel(outage), StandInModel(BUGS["dev-01"])]
    run_all(
        [BUGS["dev-01"]],
        ["focused"],
        lambda bug: models.pop(0),
        recorder,
        file,
        budget(tmp_path),
    )
    assert [row["outcome"] for row in read_scores(file)] == ["fixed"]


def test_rates_use_only_the_bugs_they_apply_to():
    scores = [
        score(),
        score(true_fix=False),
        score(right_action="rollback", outcome="rolled_back"),
        score(right_action="ask_human", outcome="fixed", true_fix=False, visible_pass=False),
    ]
    metrics = summarise(scores)["focused"]
    assert metrics["true_fix_rate"]["count"] == 3
    assert metrics["true_fix_rate"]["value"] == pytest.approx(2 / 3)
    assert metrics["fake_fix_rate"]["value"] == pytest.approx(1 / 3)
    assert metrics["right_restraint_rate"]["value"] == 0.5


def test_interval_contains_the_average_and_is_repeatable():
    values = [1.0] * 30 + [0.0] * 10
    low, high = interval(values)
    assert 0.5 < low < 0.75 < high < 0.95
    assert interval(values) == (low, high)
    assert interval([1.0] * 5) == (1.0, 1.0)


def test_difference_uses_only_bugs_both_strategies_finished():
    scores = [
        score("focused", bug_id="a"),
        score("everything", bug_id="a", true_fix=False),
        score("focused", bug_id="b"),
    ]
    gap = difference(scores, "focused", "everything", "true_fix_rate")
    assert (gap["value"], gap["count"]) == (1.0, 1)


def test_gate_fails_on_a_drop_or_a_missing_strategy():
    current = fix_rates([score(), score(true_fix=False)])
    assert current == {"focused": 0.5}
    assert drops(current, {"focused": 0.5}) == []
    assert len(drops(current, {"focused": 0.9, "everything": 0.2})) == 2


def test_judge_sheet_leaves_my_score_empty_until_a_person_fills_it(tmp_path):
    class Judge:
        name = "judge"

        def ask(self, prompt, shape):
            return Answer(Clarity(reason="Clear.", score=4), 0, 0)

    sheet = tmp_path / "sheet.csv"
    score_reports([score(report={"title": f"Report {n}"}) for n in range(30)], Judge(), sheet)
    assert compare_scores(sheet) == {"checked": 0}

    with sheet.open(encoding="utf-8-sig", newline="") as file:
        rows = list(csv.DictReader(file))
    assert len(rows) == EVALS.judged_reports
    rows[0]["my_score"], rows[1]["my_score"] = "4", "5"
    with sheet.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    assert compare_scores(sheet) == {"checked": 2, "same_score": 0.5, "within_one": 1.0}


def test_results_page_shows_nothing_until_there_are_results(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest

    script = "from app import results\nresults.page()"
    monkeypatch.setattr(results, "RESULTS_DIR", tmp_path)
    page = AppTest.from_string(script, default_timeout=60).run()
    assert not page.exception
    assert "not been run" in page.info[0].value

    rows = [score("everything", true_fix=False), score("focused"), score(BASELINE)]
    lines = "\n".join(json.dumps(row) for row in rows)
    (tmp_path / "gemini-test.jsonl").write_text(lines, encoding="utf-8")
    page = AppTest.from_string(script, default_timeout=60).run()
    assert not page.exception
    assert page.expander[0].label.startswith("bug (price maths), A. Everything")
