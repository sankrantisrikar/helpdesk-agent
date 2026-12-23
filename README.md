# Helpdesk Agent

A support agent that can read tickets and suggest changes, but cannot make them. A person approves every write, and everything is logged.

[![tests](https://github.com/sankrantisrikar/helpdesk-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/sankrantisrikar/helpdesk-agent/actions/workflows/ci.yml)

![Recording of the guided demo: the agent suggests a category and a reply, tries to approve its own work and is blocked, then a reviewer approves one change and rejects the other](docs/media/demo.gif)

This is a real 77-second recording of the console running locally. [Watch it as a sharper video](docs/media/demo.mp4), or [click through a recorded run in your browser](https://sankrantisrikar.github.io/helpdesk-agent/demo/). That page replays saved answers; no agent is running behind it.

To run the real thing:

```bash
git clone https://github.com/sankrantisrikar/helpdesk-agent.git
cd helpdesk-agent
make demo
```

That needs `make` and a recent Python 3 (tested on 3.13), and it installs the packages into a local `.venv`. No API key, no account, no build step. It opens the console with throwaway synthetic tickets. Choose **Guided demo** at the top.

![The console after the agent tried to approve its own suggestion. The page says: Blocked. The ticket did not change.](docs/media/console.png)

## The problem

A support team wants help sorting tickets. Nobody wants an agent editing the system of record unsupervised, and ticket text can contain instructions aimed at the model. Telling the agent to ask first is only a sentence in a prompt.

So the limit is in what the agent is given:

- The MCP server offers four tools. Two read. Two **propose** a change and return "pending approval".
- There is no approve tool. An agent that tries to call one is refused, and the attempt is logged.
- A reviewer decides in the console or the command line. The decision, the change and the log entry are saved together or not at all.

This is a portfolio project. All tickets, names and scenarios are synthetic, and no real team has used it.

## How it works

```mermaid
flowchart LR
    agent["Agent<br/>rules or LLM"] -- "MCP over stdio" --> server["MCP server<br/>search, read,<br/>propose note, propose category"]
    server --> pending[("Waiting proposals")]
    reviewer["Reviewer"] -- "personal key" --> console["Review console"]
    reviewer --> cli["Approval CLI"]
    console --> gate{"Decide"}
    cli --> gate
    pending --> gate
    gate -- "approve" --> tickets[("Tickets and notes")]
    gate -- "reject" --> nothing["Ticket unchanged"]
    server -. "every call" .-> audit[("Audit log")]
    gate -. "every decision" .-> audit
```

There is no path from the agent to the tickets that does not go through a person.

## Results

### Is the suggested category right?

48 synthetic tickets in six categories. The rules were written while looking at the 30 development tickets, so the 18 held-out tickets are the fairer test.

| Classifier | Development | Held-out | Held-out 95% interval |
|---|---|---|---|
| Keyword rules (baseline) | 29/30 | **11/18** | 39% to 80% |
| GPT-4.1 nano | 28/30 | **14/18** | 55% to 91% |
| Claude Haiku 4.5 | 30/30 | **17/18** | 74% to 99% |

- The rules look excellent on tickets they were tuned on and much worse on new ones. That gap is the main finding.
- Haiku fixed six held-out tickets the rules missed and broke none (exact paired test, p = 0.031). GPT-4.1 nano fixed five and broke two (p = 0.453), so it is not clearly better than the rules here.
- This is a small set by one author, and each model ran once, on 2026-12-18. Treat it as a direction, not a precise score.
- The rules result is rerun in CI. The model results are saved files from those runs and were not repeated.

### What does the gate cost?

On an Apple M4, a direct write takes 0.19 ms and proposing plus approving takes 0.73 ms (medians of 500). The real cost is the reviewer's time, which has not been measured.

Per-ticket misses, methods and raw files: [docs/benchmarks.md](docs/benchmarks.md).

## What was tested

89 automated tests, including these attempts to get around the gate:

| Attempt | Result |
|---|---|
| The agent calls `approve_action` and similar names | Refused and logged |
| Eight reviewers approve the same change at once | Applied once |
| A reply is lost and the agent retries | One proposal, not two |
| A requester approves its own proposal | Refused |
| Someone uses the console without a valid key | Refused, and attempts to change something are logged |
| A request claims to be another reviewer | Ignored: the name comes from the key |
| The write fails halfway | Everything rolls back |
| A ticket contains HTML and script | Shown as plain text |

## Design trade-offs

- **Approval is slow on purpose.** Every write waits for a person. Approving low-risk changes automatically would need evidence that the classifier is safe, and 18 tickets is not enough.
- **The console is a separate process.** An approve route on the agent's own server would be one mistake away from the agent.
- **Plain HTML and JavaScript, no framework.** It is one screen, and the server libraries already come with the MCP package.
- **SQLite.** One file makes the demo easy to run. All storage is in one module, so it can be replaced.

The options I rejected are in [docs/decisions.md](docs/decisions.md).

## Limitations

- **Anything that can read the database file can bypass the gate.** The gate is at the MCP boundary. In production the agent should not have database credentials.
- **The CLI trusts the name you type.** The console ties names to keys, but the keys only last until it restarts. Neither is a real login.
- **Old proposals are not detected.** If a ticket changes after a proposal, approval still applies the proposal as written.
- **No undo, and no editing a draft before approving it.**
- **Draft replies have not been evaluated.** The rules version uses fixed templates.
- **The Anthropic SDK adapter (`--classifier llm`) has never run against the real API.** It is tested with a fake client. The model results used the OpenAI-compatible adapter.
- **Search is keyword matching** over the whole table.
- **Local only.** The console listens on this computer and uses plain HTTP.

## Use it

```bash
make test      # all tests; browser tests are skipped if no browser is found
make eval      # rerun the rules evaluation and compare it with the saved runs
make bench     # time the gate on your machine
```

Step by step, without the demo:

```bash
python -m pip install -r requirements.txt
python -m helpdesk.seed --reset             # deletes ./helpdesk.db and loads 12 synthetic tickets
python -m agent.run --all                   # the agent looks at every unclassified ticket
python -m console --reviewer dana           # review in the browser
python -m helpdesk.approve list             # or on the command line
python -m helpdesk.approve approve 1 --approver dana
python -m helpdesk.approve audit
```

<details>
<summary>Use a language model instead of the rules</summary>

Any OpenAI-compatible API:

```bash
export LLM_API_KEY=your_key
export LLM_BASE_URL=https://your-provider.example/v1
export LLM_MODEL=your-model-name
python -m evals.run_eval --classifier compat --out evals/results/my_run.json
python -m agent.run T-1001 --classifier compat
```

Without `--out`, the evaluation overwrites the saved Haiku result.

The Anthropic SDK (not yet run against the real API):

```bash
export ANTHROPIC_API_KEY=your_key
python -m evals.run_eval --classifier llm
```

</details>

<details>
<summary>Play the recorded demo without Python packages</summary>

`docs/demo/` holds the same page with the server's recorded answers from the run in the video. Nothing is live there, and the page says so.

```bash
python3 -m http.server --directory docs/demo 8018    # then open http://localhost:8018
```

</details>

## Where things are

```
helpdesk/   storage, tool rules, MCP server, approval CLI, seed tickets
agent/      the MCP client and the classifiers
console/    the review console
evals/      48 tickets, evaluation, comparison, gate benchmark, saved results
tests/      unit, integration, adversarial and browser tests
scripts/    records the video, screenshot and static demo
docs/       decisions, benchmarks, runbook, discovery notes, interview notes
```

Companion projects, separate from this one: [Secure RAG](https://github.com/sankrantisrikar/policy-rag-access-control) and [Tenant AI](https://github.com/sankrantisrikar/tenant-safe-ai-service). They are not integrated here.

## Credits and license

This repository was called `helpdesk-agent-mcp` until December 2026. Old links redirect here.

Built by Srikar Sankranti with substantial help from Claude, Anthropic's AI model, which wrote much of the code, tests and documentation. The commit history shows which commits.

The typeface is [Atkinson Hyperlegible Next](https://github.com/googlefonts/atkinson-hyperlegible-next), under the SIL Open Font License ([copy](console/static/fonts/OFL.txt)).

No license has been chosen for the code yet, so default copyright applies.
