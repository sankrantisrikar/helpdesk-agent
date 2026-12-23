# Runbook

Scope: the prototype as built.

## Deploy

### Local (verified)

```bash
pip install -r requirements.txt
export HELPDESK_DB=/path/to/helpdesk.db     # optional; default is ./helpdesk.db
python -m helpdesk.seed                     # creates tables, loads 12 synthetic tickets if missing
python -m agent.run --all                   # spawns the MCP server over stdio and triages
python -m helpdesk.approve list
python -m console --reviewer dana           # or review in the browser; same database
```

The console listens on 127.0.0.1:8017 only. It prints one sign-in link per `--reviewer`. Keys last until it stops. Use `--port` to change the port and `--demo` for throwaway data.

The MCP server is not a long-running service here. The agent starts it as a subprocess (`python -m helpdesk.server`) and stops it when done. Another MCP client can start it the same way.

Environment variables:

| Variable | Used by | Default |
|---|---|---|
| `HELPDESK_DB` | server, seed, approve CLI, console | `helpdesk.db` |
| `HELPDESK_ACTOR` | server; the actor name written to the audit log | `agent` |
| `ANTHROPIC_API_KEY` | LLM classifier only | none |
| `MODEL` | LLM classifier only | `claude-haiku-5-5` |

### Docker

```bash
docker build -t ticket-agent .
docker run --rm ticket-agent                                           # runs the tests
docker run --rm -v helpdesk-data:/data ticket-agent python -m helpdesk.seed
docker run --rm -v helpdesk-data:/data ticket-agent python -m agent.run --all
docker run --rm -it -v helpdesk-data:/data ticket-agent python -m helpdesk.approve list
```

The database lives on the `/data` volume. Without the volume, data is lost when the container exits. The console is not meant to run in the container: it listens on localhost only.

### CI

`.github/workflows/ci.yml` runs on every push and pull request. It runs the tests, reruns the rules eval and fails if the saved result changes, runs the browser tests, and builds the Docker image and runs the tests inside it.

## Health checks

Run these first when something looks wrong:

```bash
python -m pytest -q                      # expect all tests to pass
python -m helpdesk.approve list          # is the queue growing?
python -m helpdesk.approve audit         # last 50 audit rows
```

## When something breaks

| Symptom | Likely cause | What to do |
|---|---|---|
| `error: read_ticket failed: ... unknown ticket` | Wrong id, or the agent and the CLI use different databases | Check `HELPDESK_DB` in both shells. Run `python -m helpdesk.seed` if the database is new. |
| `error: step limit of N tool calls reached` | The agent tried more calls than its budget | This is the guard working. Check the audit log for what it called. Raise `--max-steps` only if the extra calls are expected. |
| `error: action N was already approved` or `already rejected` | Two reviewers decided the same action, or a repeat command | No action needed. The first decision stands. |
| `error: no pending action with id N` | Wrong id or wrong database | Run `approve list --status all`. |
| `error: X cannot decide its own proposal` | The approver name matches the name that made the proposal | A different person must decide. |
| `add_note gave no reply within 30 seconds` | The MCP server is stuck or slow | Run the agent again. An identical waiting proposal is reused, not queued twice. |
| Console says "That key was not accepted" | The console restarted, so the old key is gone | Open the new link from its terminal. |
| `sqlite3.OperationalError: database is locked` | Another process holds a write lock for more than 10 seconds | Find the other process. Retry. Do not delete lock or journal files while a process is running. |
| `sqlite3.ProgrammingError: SQLite objects created in a thread...` | A server tool was written as a sync function | Tools in `helpdesk/server.py` must be `async def`. Sync tools run in worker threads. |
| `ANTHROPIC_API_KEY is not set` | LLM classifier chosen without a key | Set the key, or use `--classifier rules`. |
| LLM proposals are all `general` with reason `unparseable model output` | The model did not return the expected JSON | The adapter falls back to `general` on purpose. Inspect the reason text in the agent output. This path is unverified against the real API. |
| Agent proposes wrong categories | Classifier quality | Reject the proposals. Check `evals/results/` for known weak categories. |
| Pending queue keeps growing | Nobody is reviewing | Stop running the agent until the queue is cleared. |

## Recover

**Back up before any manual fix.** With no agent or CLI running:

```bash
cp "$HELPDESK_DB" "$HELPDESK_DB.bak"
```

**The agent queued bad proposals.** Nothing was applied. Reject each one:

```bash
python -m helpdesk.approve list
python -m helpdesk.approve reject <id> --approver <name> --reason "bad batch"
```

There is no bulk reject command yet.

**A wrong proposal was approved.** There is no undo command. Find what changed:

```bash
python -m helpdesk.approve audit --limit 200
```

For a wrong category, queue a corrective `change_category` through the MCP server and approve it. For a wrong note, there is no delete path in the tools. Removing it needs a manual database edit, which bypasses the audit log. Record the edit by hand.

**The database is lost or corrupt.** Restore the last backup file. For a demo reset:

```bash
python -m helpdesk.seed --reset     # deletes the database file and reseeds. All history is lost.
```

**Emergency stop.** The agent only runs when someone starts it. Stop the `agent.run` process. Pending proposals stay pending and nothing is applied without a reviewer.

## What the audit log tells you

Each row has a timestamp (UTC), an actor, an event and a JSON detail.

| Event | Meaning |
|---|---|
| `tool_call.<tool>` | The agent called a tool. `outcome` shows ok or the validation error. |
| `pending_action.created` | A write was queued. Includes the full payload. |
| `pending_action.approved` / `pending_action.rejected` | A person decided. The actor is the approver name. |
| `tool_call.refused` | The agent called a tool that does not exist, or sent the wrong argument types. |
| `console.unauthorized` | Someone tried to change something in the console without a valid key. |
| `seed.loaded` | The seed script added tickets. |

Note text is stored in the `pending_action.created` row. The `tool_call.add_note` row stores only its length.
