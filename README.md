# You Break It: Self-Repairing Website AI Agent

You break it, AI fixes it.

Pick a way to break a small online shop. An AI agent notices that customers can't use it, reads the logs and the code, writes a fix, tests it on a copy and reopens the shop. You watch each step, and can then look at every prompt, answer, token count and cost.

The shop, its customers and its failures are simulated. The repairs are not: the agent, which uses Gemini, reads real tracebacks and edits real Python and HTML.

The project was built to answer one question: **how much does careful context improve an AI repair agent?**

## Results

The full test has not been run yet. The comparison was planned before any test result existed. It is described in [docs/design.md](docs/design.md#how-the-strategies-are-compared).

The same agent repairs 40 test bugs with three kinds of context: every file and log line, only the parts linked to the failure, and those parts plus lessons from earlier incidents. A rule with no AI, "always undo the newest release", is the baseline.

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

This needs no key. A stand-in plays prepared answers, and the page says so. To use Gemini, copy `.env.example` to `.env`, add your key, set `live_model = "gemini"` in `settings.toml` and start it with:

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
