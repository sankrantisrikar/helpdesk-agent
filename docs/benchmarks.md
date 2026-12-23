# Benchmarks

Every number here comes from a file in `evals/results/`. Nothing is typed in from memory.

## 1. Is the suggested category right?

48 synthetic tickets, 8 per category. 30 are for development and 18 are held out. 24 are marked hard: they contain misleading keywords or two requests at once.

```bash
make eval      # reruns the rules offline, then prints the tables below from the saved runs
```

| Classifier | Dev | Held-out | Held-out 95% interval | Against rules, held-out |
|---|---|---|---|---|
| Keyword rules (baseline) | 29/30 (0.967) | 11/18 (0.611) | 0.39 to 0.80 | baseline |
| GPT-4.1 nano | 28/30 (0.933) | 14/18 (0.778) | 0.55 to 0.91 | fixed 5, broke 2, p = 0.453 |
| Claude Haiku 4.5 | 30/30 (1.000) | 17/18 (0.944) | 0.74 to 0.99 | fixed 6, broke 0, p = 0.031 |

The interval is a Wilson interval. The p-value is an exact McNemar test, which looks only at the tickets where the two classifiers disagree.

Where each run came from:

| Run | File | When | Reproducible here? |
|---|---|---|---|
| Rules | `rules.json` | Rerun on 2026-12-23 with identical output. CI checks this on every push. | Yes, offline |
| Claude Haiku 4.5 | `compat.json` | One run on 2026-12-18, temperature 0, through a university OpenAI-compatible gateway | Needs a key |
| GPT-4.1 nano | `compat_gpt41nano.json` | One run on 2026-12-18, same gateway and settings | Needs a key |
| Anthropic SDK adapter (`--classifier llm`) | none | Not yet run | Needs a key |

The two model runs were **not** repeated for this version. The files are the originals from the author's Mac. Their 48 labels and splits were checked against `evals/tickets.jsonl`.

### What each one got wrong on held-out tickets

| Held-out ticket | Correct | Keyword rules (baseline) | GPT-4.1 nano | Claude Haiku 4.5 |
|---|---|---|---|---|
| E08 Locked out, payment failed? | billing | account_access | account_access | account_access |
| E14 Email notifications stopped | outage | general | correct | correct |
| E24 Invoice portal access | account_access | billing | correct | correct |
| E31 Return a faulty headset | hardware | correct | cancellation | correct |
| E32 Kiosk is down | hardware | outage | correct | correct |
| E38 End my plan | cancellation | general | correct | correct |
| E40 Trial ending | cancellation | billing | correct | correct |
| E47 Planned maintenance? | general | correct | outage | correct |
| E48 Does the reader work with tablets? | general | hardware | hardware | correct |

### Rules baseline in detail

| Split | Easy | Hard |
|---|---|---|
| Dev | 18/18 | 11/12 |
| Held-out | 4/6 | 7/12 |

| Category, held-out (3 tickets each) | Precision | Recall |
|---|---|---|
| billing | 0.500 | 0.667 |
| outage | 0.667 | 0.667 |
| account_access | 0.667 | 0.667 |
| hardware | 0.667 | 0.667 |
| cancellation | 1.000 | 0.333 |
| general | 0.500 | 0.667 |

### How to read this

- **The drop from 0.967 to 0.611 is the main finding about the rules.** They were written with the dev tickets in view. They were frozen before the first held-out run and have not changed since.
- **Haiku beating the rules is a hint, not proof.** It rests on six tickets, and two models were compared, so p = 0.031 is weaker than it looks.
- **GPT-4.1 nano is not clearly better than the rules** on this set. Its intervals overlap heavily, and it broke two tickets the rules got right.
- **All three miss E08 the same way.** The ticket may be ambiguous. The label was left alone, because changing it after seeing the results would be cheating.
- **The held-out set is not blind.** The same author wrote the tickets and the rules.
- **Draft replies were not scored.**

## 2. What does the approval gate cost in time?

```bash
make bench     # a few seconds; writes evals/results/gate_latency.json
```

| Operation | Runs | Median | 95th percentile |
|---|---|---|---|
| Direct write, no gate (baseline) | 500 | 0.19 ms | 0.23 ms |
| Propose, then approve, same process | 500 | 0.73 ms | 0.85 ms |
| Propose over MCP (stdio) | 500 | 1.16 ms | 1.49 ms |
| Full triage of one ticket with the rules, over MCP | 60 | 4.48 ms | 6.23 ms |

Measured once on 2026-12-23: Apple M4, macOS, Python 3.13.5, SQLite on the local disk. Expect other numbers on other machines.

The gate adds about half a millisecond of computer time per write. That is not its real cost. The real cost is a person reading each proposal, which has not been measured.

## 3. Does the gate hold?

These are tests, not measurements. See `tests/test_adversarial.py` and `tests/test_console.py`.

| Attempt | Result |
|---|---|
| Agent calls `approve_action` and five similar names over MCP | Refused and audited. Ticket and proposal unchanged. |
| 8 reviewers approve the same action at the same moment | 1 succeeds, 7 are told it is already approved, 1 note is written |
| 8 identical proposals at the same moment | 1 row |
| A tool reply arrives too late and the agent retries | 1 proposal, nothing applied |
| The requester approves its own proposal | Refused |
| The write fails halfway | Decision, write and audit row all roll back |
| Console request with no key, a wrong key or a malformed key | 401. Attempts to change something are audited. |
| Console request that claims another reviewer's name | Ignored. The name comes from the key. |
| Ticket text that contains HTML and script | Shown as text |
