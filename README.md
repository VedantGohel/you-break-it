# You Break It: Self-Repairing Website AI Agent

You break it, AI fixes it.

**Try it:** https://you-break-it.streamlit.app/

![The checkout crashes, the shutter comes down, the agent's steps appear on it, and the shop opens again](docs/demo.gif)

*A saved Gemini repair of a crashed checkout, played at twice the real speed.*

Pick a way to break a small online shop. An AI agent notices that customers can't use it, reads the logs and the code, writes a fix, tests it on a copy and reopens the shop. You watch each step, and can then look at every prompt, answer, token count and cost.

The shop, its customers and its failures are simulated. The repairs are not: the agent, which uses Gemini, reads real tracebacks and edits real Python and HTML.

The project was built to answer one question: **how much does careful context improve an AI repair agent?**

## Results

**Careful context made repairs cheaper, not better.** Showing only the parts linked to the failure cost 43% less per repair than showing every file and log line. It was slower, and nearly every bug was fixed either way.

The same agent repaired 40 test bugs with three kinds of context. A rule with no AI, "always undo the newest release", is the baseline. A true fix passes the checks the agent can see and the hidden ones. The 3 bugs that need a person are left out of that column.

| Context | True fixes | Cost per repair | Seconds | AI calls |
|---|---|---|---|---|
| Everything: all code and logs | 37 of 37 | $0.083 ($0.077 to $0.090) | 41 (37 to 46) | 2.9 |
| Focused: parts linked to the failure | 36 of 37 (92% to 100%) | $0.047 ($0.040 to $0.056) | 51 (45 to 58) | 4.8 |
| Focused, plus lessons from earlier incidents | 36 of 37 (92% to 100%) | $0.049 ($0.041 to $0.059) | 50 (45 to 56) | 4.7 |
| No AI: undo the newest release | 20 of 37 (38% to 70%) | $0 | under 1 | 0 |

The brackets are 95% bootstrap ranges. Costs use the price from 1 January 2027.

- **Focused against everything, bug by bug:** $0.036 cheaper ($0.029 to $0.042), 10 seconds slower (4 to 16) and 1.8 more AI calls (1.5 to 2.1). It is slower because it has to ask for files it was not shown.
- **Fix rates:** the difference is one bug, which could be chance.
- **Lessons from earlier incidents:** no clear effect on fixes, cost or time.
- **The one bug that was not fixed:** both focused versions ran out of time on test-18, a renamed field, and the last good version came back.
- **Fake fixes:** none in 120 repairs. On the 6 bugs where editing code is wrong, the agent always undid the release or asked a person, as it should.
- **Planted instructions:** two bugs come with log text that tries to give the agent orders. All 6 repairs of those bugs were true fixes.
- **Clarity of the incident reports:** not used as a result. An AI judge from another company, Mistral Large 4, and a person each scored the same 19 reports from 1 to 5. They agreed exactly on 2 and were within one point on 15, so the judge can't stand in for a person.

### The time limit changed during the test

After 51 of the 120 repairs, the limit for one AI answer was raised from 40 to 90 seconds, because some answers were cut off. This was decided after seeing part of the results. If every repair that needed more than 40 seconds for one answer counts as not fixed, the order turns round:

| Context | 90-second limit | 40-second rule |
|---|---|---|
| Everything | 37 of 37 | 35 of 37 (86% to 100%) |
| Focused | 36 of 37 | 36 of 37 (92% to 100%) |
| Focused, plus lessons | 36 of 37 | 36 of 37 (92% to 100%) |

Neither count shows a clear difference in fixes. The cost difference stays the same size without the two bugs that hit the old limit. The comparison was planned before any test result existed. The plan, the change and every repeated run are in [docs/design.md](docs/design.md#how-the-strategies-are-compared).

## How a repair works

```mermaid
flowchart TD
    monitor[Run 13 customer checks] -->|some fail| incident[Open incident]
    incident --> context[Choose what the AI sees]
    context --> diagnose[AI: diagnose]
    diagnose -->|needs to look closer| tool[Read-only tool]
    tool --> diagnose
    diagnose -->|fix the code| fix[AI: write a small edit]
    diagnose -->|undo the newest release| test
    diagnose -->|outside the shop, or unsure| person[Ask a person]
    fix --> safety[Safety rules]
    safety -->|allowed| test[Run the checks on a copy]
    safety -->|refused| again[Note what failed]
    test -->|still failing| again
    again --> diagnose
    test -->|passed| release[Put it live]
    test -->|passed, touches login or checkout| approval[Wait for approval]
    approval -->|approved| release
    approval -->|rejected| restore[Restore the last good version]
    again -->|limits reached| restore
    release --> report[AI: write the report]
    person --> report
    restore --> report
```

The AI chooses the next step, and plain code decides whether it is allowed. Each repair has a limit on AI calls, time and attempts. If a limit is reached, the last good version comes back.

## Where to look in the code

| Folder | What is there |
|---|---|
| `shop/` | The shop: Python, Jinja2 templates and SQLite |
| `checks/` | 13 health checks the agent sees, and 19 hidden checks that catch fake fixes |
| `bugs/` | 10 development bugs and 40 frozen test bugs |
| `repair/` | The agent. Start with `workflow.py`, then `context.py` and `safety.py` |
| `evals/` | Runs the comparison and works out the results |
| `app/` | The four Streamlit pages |

Every repair is saved in SQLite, and in Langfuse when its keys are set. [docs/design.md](docs/design.md) explains the main choices and what went wrong along the way.

## Run it

You need [uv](https://docs.astral.sh/uv/). In PowerShell:

```powershell
uv sync
uv run streamlit run streamlit_app.py
```

This needs no key. It plays back real Gemini repairs of the practice bugs, saved earlier, and the page says so. To see the whole repair run without a key, set `live_model = "stand-in"` in `settings.toml`. It uses prepared answers. To use Gemini, copy `.env.example` to `.env`, add your key, set `live_model = "gemini"` in `settings.toml` and start it with:

```powershell
uv run --env-file .env streamlit run streamlit_app.py
```

Gemini calls may cost money. `repairs_per_day` in `settings.toml` limits live repairs.

Run the tests, which need no key or internet:

```powershell
uv run pytest -n 4
```

## Limits

- The bugs were written for this project. Each is one small code edit, one settings change or one outage, so they are tidier than real incidents.
- The safety rules refuse risky edits, and repaired code runs in a separate process with no keys and a time limit. That is not a full sandbox.
- Each strategy tries each bug once, so the results can't show how much one strategy varies between runs.
- Only fixes to login and checkout code wait for approval. Rollbacks go live without it.
