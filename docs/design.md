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

## The report judge

An AI judge scores how clear the incident reports are. It is Mistral Large 4, from another company, so that Gemini doesn't grade its own work. The sample of 20 reports and the scoring instructions were fixed before the first call. The person who scored the same reports saw neither the strategy nor the judge's scores.

One report has no AI score, because that call was cut off and the limit of 20 calls was kept. On the other 19, the judge and the person gave the same score 2 times and were within one point 15 times. The person's average was 4.3 and the judge's was 3.5. That is not enough agreement, so the judge can't stand in for a person and its scores are not used as a result. Neither the judge nor the scale was changed afterwards to make them agree.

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

### A change made during the test

On 31 December 2026 the test was paused after 51 of its 120 AI repairs. Some answers needed more than the 40 seconds allowed for one AI call. Google received that limit too and stopped at about 39 seconds. This happened five times: once in test-14 with everything, three times in test-18 with everything and once in test-18 with focused. The runner wrongly treated these as outages and repeated them, although the plan above counts them as failures.

The limit for one AI call was then raised from 40 to 90 seconds. This was decided after part of the results was known, so:

- **Nothing else changed.** The prompts, context, budgets and the 90-second limit for a whole repair are the same. The two setups are `cf000a838ce9` with 40 seconds and `921dd393c704` with 90. The code refuses any other mix.
- **The other 50 finished repairs were kept.** None of their AI calls had failed, and the longest took 38 seconds.
- **test-14 with everything was run once more** and that result counts, because its first try had been thrown away. Its old score is in `gemini-test-replaced.jsonl`.
- **A call that runs past 90 seconds counts as a failure** and is not repeated. Lost connections and quick errors from Google are still repeated. Every failed call is in `gemini-test-failed-calls.jsonl`.
- **Both counts are reported.** The second one treats every repair that needed more than 40 seconds for one call as not fixed: `python -m evals.time_limit`.

The 90 seconds for a whole repair are only checked between steps, so one repair can now take up to about 3 minutes.

Six runs were thrown away and repeated in the whole test, all before the change:

| Reason | Everything | Focused | Focused, plus lessons |
|---|---|---|---|
| Lost internet connection | 0 | 1 (test-03) | 0 |
| Ran past 40 seconds | 4 (test-14 once, test-18 three times) | 1 (test-18) | 0 |

The split is uneven, so repeating these runs helped "everything" most. That is why the results are shown both ways. After the change, three calls took longer than 40 seconds, one for each strategy: test-14 with everything (61 seconds), test-18 with focused (stopped at 89) and test-18 with lessons (52).

The cost of the thrown-away runs is not in the averages. Google sent no token counts for the calls that were cut off, so their real cost is not known.

Two fixes came after the test. A lost connection used to crash a repair, because Google's library reports it with an error the code did not know. `repair/model.py` now treats it as a temporary error, which ends the repair and brings the last good version back. The prompts, the context and the choices the agent makes are the same as in the test.

The first test run on Linux found that error traces there still named the folder Python is installed in. `checks/runner.py` now hides it. On Windows, where the full test ran, that folder was already hidden, so nothing the agent saw in the test changes.

Limits of the method: one run per bug can't show how much the same strategy varies between runs. The bugs were written for this project, so they are tidier than real ones. The approval step is always answered yes, so the scores measure the agent alone.

One measure is known to be slightly unfair. The agent is told to answer "none" when the cause is outside the shop, and a wrong value in `config.json` can be read that way. In one of the 30 development runs it described such a fault correctly, undid the release, and still answered "none", which counts as a wrong cause. This can affect the 3 test bugs caused by settings. It was found before the test run and left as it is, so the development and test results come from the same agent.

Costs are worked out from the token counts Gemini reports, at the prices that apply from 1 January 2027: $1.50 per million tokens in and $7.50 per million out. The runs were made on 31 December 2026, when the price was half that, so their real cost was about half of what is shown.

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
