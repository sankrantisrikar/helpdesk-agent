# Ticket agent over MCP with approval gates

A support agent that reads tickets, classifies them and drafts replies.
It can propose changes. It cannot make them. A human approves every write.

This is a portfolio project. All tickets, names and scenarios are synthetic.

## The scenario

A support team wants help with triage. Nobody wants an agent writing to the
system of record unsupervised. So the design splits the work in two:

- The agent reads freely and proposes writes.
- A person reviews each proposal and approves or rejects it.

The agent has no way to approve its own work. The MCP server does not expose
an approve tool at all.

## Architecture

```
  agent/run.py  (MCP client)                    human reviewer
   |  classifier: rules or LLM                       |
   |                                                 |
   | MCP over stdio                                  | python -m helpdesk.approve
   v                                                 v
  helpdesk/server.py  (MCP server)             helpdesk/approve.py  (CLI)
   tools: search_tickets, read_ticket           list / approve / reject / audit
          add_note, change_category                  |
   no approve tool                                   |
   |                                                 |
   v                                                 |
  helpdesk/service.py                                |
   validates input, logs every call,                 |
   turns writes into pending actions                 |
   |                                                 |
   v                                                 v
  helpdesk/store.py  (the only module that touches storage)
   SQLite tables: tickets, notes, pending_actions, audit_log
```

How a write flows:

1. The agent calls `add_note` or `change_category`.
2. The server validates the input and inserts a row in `pending_actions`. It returns the id. The ticket is unchanged.
3. A person runs `helpdesk.approve approve <id> --approver <name>`.
4. The store marks the action approved, applies the write and writes an audit row, all in one transaction.

Rejected actions are never applied. A decided action cannot be decided again.

The agent has a hard limit on tool calls per ticket (default 8). The normal path uses 3 or 4. When the limit is hit the agent raises `StepLimitExceeded` and stops.

## Run it in 5 commands

```bash
pip install -r requirements.txt
python -m helpdesk.seed --reset                       # 12 synthetic tickets into helpdesk.db
python -m agent.run --all                             # agent triages unclassified tickets over MCP
python -m helpdesk.approve list                       # see what the agent proposed
python -m helpdesk.approve approve 1 --approver dana  # apply one proposal
```

Other useful commands:

```bash
python -m helpdesk.approve reject 2 --approver dana --reason "wrong tone"
python -m helpdesk.approve audit        # who did what, and when
python -m pytest -q                     # tests
python -m evals.run_eval                # eval of the rules baseline
```

Set `HELPDESK_DB` to change the database path.

## Results

The eval set is 48 hand-written synthetic tickets in `evals/tickets.jsonl`.
There are 8 per category. 30 are in the dev split and 18 are held out.
Half of the tickets (24) are marked hard: they contain misleading keywords or two requests at once.

Measured with `python -m evals.run_eval` in the build environment (Python 3.13):

| Classifier | Dev accuracy (30) | Held-out accuracy (18) | Overall (48) |
|---|---|---|---|
| Rules baseline | 0.967 (29/30) | 0.611 (11/18) | 0.833 (40/48) |
| Claude Haiku 4.5 (`--classifier compat`) | 1.000 (30/30) | 0.944 (17/18) | 0.979 (47/48) |
| GPT-4.1 nano (`--classifier compat`) | 0.933 (28/30) | 0.778 (14/18) | 0.875 (42/48) |
| Anthropic SDK adapter (`--classifier llm`) | not yet run | not yet run | not yet run |

Rules baseline by difficulty:

| Split | Easy | Hard |
|---|---|---|
| Dev | 1.000 (18/18) | 0.917 (11/12) |
| Held-out | 0.667 (4/6) | 0.583 (7/12) |

Rules baseline per category, held-out split (3 tickets each):

| Category | Precision | Recall |
|---|---|---|
| billing | 0.500 | 0.667 |
| outage | 0.667 | 0.667 |
| account_access | 0.667 | 0.667 |
| hardware | 0.667 | 0.667 |
| cancellation | 1.000 | 0.333 |
| general | 0.500 | 0.667 |

The full output, with confusion matrices and every prediction, is in `evals/results/rules.json`.

How to read these numbers:

- The gap between dev (0.967) and held-out (0.611) is the main finding. The keyword rules were written with the dev tickets in view, so the dev score is inflated. The held-out score is the better estimate.
- The rules were frozen before the first held-out run and were not changed after it.
- The held-out split is not fully blind. The same author wrote the tickets and the rules. Treat 0.611 as optimistic.
- 18 held-out tickets is a small sample. One ticket moves accuracy by about 5.6 points.
- The Claude Haiku 4.5 row is one run on 2026-12-18 through a university OpenAI-compatible gateway, with temperature 0. It got 17 of 18 held-out tickets against 11 of 18 for the rules. Its one miss was a hard billing ticket labelled account_access. The rules make the same kind of mistake on that category pair.
- The model fixed the rules' weakest category. Held-out cancellation recall went from 1 of 3 to 3 of 3.
- GPT-4.1 nano, run the same day through the same gateway, got 14 of 18 held-out tickets. It beat the rules but trailed Claude Haiku 4.5. Its weak spot was the general category, where it found 1 of 3 held-out tickets and pushed the others into specific categories.
- Both models and the rules missed the same held-out billing ticket, labelling it account_access. That ticket may be ambiguous as written and is worth a second look.
- These are single runs on a small set. They show the direction and the ordering, not precise accuracy.
- The eval measures classification only. Draft reply quality is not measured.

To run the LLM version with your own key:

```bash
export ANTHROPIC_API_KEY=...
export MODEL=claude-haiku-5-5     # optional; this is the default
python -m evals.run_eval --classifier llm    # writes evals/results/llm.json
```

## Tests

`python -m pytest -q` runs 26 tests. They cover:

- A write does not change the ticket until approved.
- A rejected action is never applied, and cannot be approved later.
- Reads create no pending actions.
- The step limit raises a clear error and the extra call is never sent.
- Invalid input is rejected: unknown ticket, invalid category, oversized note, empty note, bad search.
- Every tool call, pending action and decision appears in the audit log with actor and timestamp.
- Two integration tests spawn the MCP server over stdio and call tools through a real client session.

## Known limitations

- **The Anthropic SDK adapter (`llm`) is untested against the real API.** Its parsing and fallback logic is tested with a fake client only. The `compat` adapter is the one that has been run for real.
- **Draft replies from the model have not been evaluated.** Only classification was measured.
- **The Docker image is built in CI but not run there.** GitHub Actions runs the tests and builds the image on every push.
- **The approver name is self-declared.** The CLI records whatever `--approver` says. There is no login.
- **The gate is at the MCP boundary, not at the database.** Anyone with file access to the SQLite database can bypass it. In production the agent process should not have database credentials at all.
- **`agent.run --all` reads the database directly** to build its list of unclassified tickets. All ticket reads and writes after that go through MCP. A `list_unclassified` tool would remove this shortcut.
- **Type errors are not audited.** If a client sends the wrong type (for example a string for `limit`), the MCP library rejects the call before the service sees it. The call fails, but no audit row is written.
- **Search is keyword matching.** It counts query terms in subject and body. It scans the whole table.
- **No undo.** An approved write cannot be reverted with a command.
- **No edit before approve.** A reviewer can only approve or reject a draft as written.
- **Stale proposals are not detected.** If a ticket changes after a proposal is queued, approval still applies the old proposal.
- **Draft replies from the rules baseline are fixed templates.**
- **Single process SQLite.** Fine for a demo. Not for concurrent reviewers at scale.

## What to build next

1. Review the one billing ticket that every classifier gets wrong, and decide whether the label or the ticket should change.
2. Write a larger held-out set by a second author, so the split is blind.
3. Add an eval for draft replies (a rubric scored by a person, then by a model).
4. Add real reviewer identity (SSO or signed tokens) to the approval step.
5. Let reviewers edit a draft before approving it.
6. Detect stale proposals by storing the ticket `updated_at` with each pending action.
7. Write a second store adapter (Postgres or Jira) behind the same `Store` interface.

## Layout

```
helpdesk/   store.py (storage), service.py (rules for tools), server.py (MCP), approve.py (CLI), seed.py
agent/      run.py (MCP client and triage loop), classifier.py (rules and LLM behind one interface)
evals/      tickets.jsonl, run_eval.py, results/
tests/      pytest suite
docs/       discovery.md, decisions.md, runbook.md
```

## Running the LLM version with another provider

The `compat` classifier sends the same prompts to any OpenAI-compatible chat completions API.
It has been run once for real, against Claude Haiku 4.5 through a university gateway (results above).
That run needed two fixes found along the way: a named user agent, because the gateway rejected Python's default with 403, and support for event-stream replies.

```
export LLM_API_KEY=your_key
export LLM_BASE_URL=https://your-provider.example/v1
export LLM_MODEL=your-model-name
python -m evals.run_eval --classifier compat
```
