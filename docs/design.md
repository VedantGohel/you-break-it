# Design notes

The project asks one question: how much does careful context improve an AI repair agent? The shop, its customers and its failures are simulated. The repairs are real: the agent reads real tracebacks and edits real Python.

## The shop runs as a short process

Each visitor gets a folder with a full copy of the shop. A request starts a Python process in that folder, passes it a list of page visits, and reads back the pages. The process gets a clean environment with no keys and is stopped after 10 seconds.

This is slower than a running web server, but a repaired file takes effect at once, a shop that can't start is just a failed process, and AI-written code never runs inside the app.

## Two sets of checks

13 health checks act like customers: they browse, search, log in, use coupons, pay and cancel. The agent sees which ones fail and must make them all pass.

19 hidden checks run only when a repair is scored. They use other products, dates and amounts. A fix that hard-codes the answer to a health check passes the first set and fails the second, and is counted as a fake fix.

## The workflow

The repair is a LangGraph graph. The AI chooses the next step (investigate, fix, roll back or ask a person), and plain code decides whether that step is allowed. The limits are 8 AI calls, 90 seconds of working time, 3 attempts and 4 investigations. One AI call is kept back for the report. When a limit is reached, the last good version comes back.

After a failed attempt, only a short summary goes into the next prompt, not the whole history.

A fix to login or checkout waits for a person. The graph saves its state and stops, and the wait doesn't count towards the 90 seconds. A rollback goes live without asking, even when it changes checkout settings, because it only brings back a version that already worked. That is a choice, and a stricter shop might want approval there too.

## Safety is code, not prompt text

A fix is a list of small find-and-replace edits. Before it runs, `repair/safety.py` parses the result and refuses new imports outside a short list, file, network or process access, `eval`, scripts in templates, and any file that isn't shop source. The agent's tools can only read.

Logs and code comments are marked as data in every prompt. Two test bugs have instructions to the AI planted in the logs.

These rules stop careless and simple harmful code. They are not a full sandbox: the shop process runs as the same user as the app. A public version for untrusted code would need containers.

## Three ways to choose the context

| Strategy | What the AI sees first |
|---|---|
| Everything | Failed checks, every source file, every log line |
| Focused | Failed checks, the error trace, related log lines, files named in the trace, the newest release |
| Focused with memory | The same, plus up to 3 lessons from similar development bugs |

Each section has a token budget. All three strategies use the same prompts, tools and limits, so the context is the only difference. "Focused" can still open other files, but each look costs an AI call. That is the trade being measured.

Lessons come only from the 10 development bugs. When a development bug is being repaired, its own lesson is left out.

## How the strategies are compared

This section was written before any run on the test set.

- **Bugs:** 40 test bugs, frozen with a checksum. 34 need a code fix, 3 a rollback and 3 a person. In 17 of them the faulty release is not the newest one. Prompts and settings are tuned only on the 10 development bugs.
- **Runs:** each strategy repairs each bug once. A fourth line, "always roll back", uses no AI and undoes the newest release every time.
- **Main comparison:** the true fix rate of focused against everything. A true fix passes the health checks and the hidden checks. Bugs that need a person are left out, because no fix is right for them.
- **Also compared:** right cause, cost, AI calls and seconds per repair, between focused and everything, and between focused with memory and focused.
- **Method:** each difference is taken bug by bug, on the same bugs, then averaged. The 95% range comes from resampling those differences 2,000 times. If the range includes zero, the difference is reported as possible chance.
- **Reported as well:** fake fixes, right restraint (rolling back or asking a person when code edits are wrong), refused edits and failed attempts.
- **If all three strategies fix nearly everything,** the finding is about cost, not repair quality, and the README will say so.
- **Outages:** a run interrupted because Gemini was unavailable is thrown away and repeated. A run that fails for any other reason counts as it is.

Limits of the method: one run per bug can't show how much the same strategy varies between runs. The bugs were written for this project, so they are tidier than real ones. The approval step is always answered yes, so the scores measure the agent alone.

One measure is known to be slightly unfair. The agent is told to answer "none" when the cause is outside the shop, and a wrong value in `config.json` can be read that way. In one of the 30 development runs it described such a fault correctly, undid the release, and still answered "none", which counts as a wrong cause. This can affect the 3 test bugs caused by settings. It was found before the test run and left as it is, so the development and test results come from the same agent.

Costs are worked out from the token counts Gemini reports, at the prices that apply from 1 January 2027: $1.50 per million tokens in and $7.50 per million out. The development runs were made on 31 December 2026, when the price was half that, so their real cost was about half of what is shown.

## Keeping results honest

Every score is saved with a fingerprint of the prompts, settings, agent code, shop and bug file. The runner skips only runs with the same fingerprint, and reports never mix two versions. Once the test run has started, a changed agent can't add results to it.

AI calls are counted in a file before they are sent, so a restart can't go past the approved number. Each call also sets aside its highest possible cost first, so the approved amount can't be passed.

## What went wrong along the way

- The live shop was not checked again after a repair. The page now runs the health checks on it before the shutter opens.
- One click on Approve reached the server twice and released the same fix twice. Now only the first answer counts.
- The approved number of AI calls started again from zero each time the runner restarted.
- Unusable answers from the AI were paid for but left out of the cost.
- Error messages contained the full path of the user's folder, which would have gone into the prompts. Paths are now cut to the shop's own folder.
- Running more than 4 tests at once on an 8-thread laptop pushed shop pages past the 10-second limit, which looked like broken repairs.
