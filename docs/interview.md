# Walking through this project

Notes for explaining the project out loud. The answers are short on purpose: read the linked code and be ready to go deeper.

## The two-minute version

1. **The problem.** A support team wants help sorting tickets, but nobody wants an agent editing the system of record alone.
2. **The choice.** The agent gets tools to read and to propose. It gets no tool to approve. The limit is in what the server offers, not in a prompt.
3. **The proof.** In the demo the agent tries to approve its own work. The server answers "Unknown tool", the ticket does not change, and the attempt is in the audit trail.
4. **The honest number.** Rules that scored 29/30 on tickets I had seen scored 11/18 on tickets I had not. That is why a person still checks.

## Code to know well

| Path | Why it matters |
|---|---|
| `helpdesk/store.py`, `decide_action` | The decision, the write and the audit row share one transaction. The `UPDATE ... WHERE status = 'pending'` picks a single winner. |
| `helpdesk/store.py`, `create_pending_action` | `BEGIN IMMEDIATE` takes the write lock before looking for a duplicate. |
| `helpdesk/server.py`, `AuditedServer` | Records calls the MCP library rejects before tool code runs. |
| `agent/run.py`, `ToolRunner` | The step limit and the timeout. |
| `console/app.py`, `reviewer_for` | The approver name comes from the key, never from the request. |

## Likely questions

**Why not tell the agent to ask before writing?**
Ticket text can carry instructions aimed at the model. A rule in a prompt can be talked around. A tool that does not exist cannot be called.

**A tool call times out. Did the write happen?**
You cannot know from the client. So the retry has to be safe: an identical waiting proposal is returned instead of queued again.

**What would break this today?**
Anything that can write to the SQLite file. The gate is at the MCP boundary. In production the agent would run without database credentials.

**Is Claude Haiku 4.5 better than the rules?**
Probably, on this data. It fixed six held-out tickets and broke none. But that is 18 tickets, one run and one author.

**What would you do next?**
Detect stale proposals, get a second person to write a blind test set, and measure how long reviewers take.

## Three questions to answer without help

1. Two reviewers click Approve at the same moment. Walk through what SQLite does, line by line, and say which statement decides the winner.
2. Why does `create_pending_action` need `BEGIN IMMEDIATE` when `decide_action` does not?
3. The rules scored 0.967 and then 0.611. What happened, and how would you design the next test set?

## Resume bullets

Both are backed by files in this repository.

- Built an MCP support agent whose writes wait for human approval: the server exposes no approve tool, decisions are atomic under 8-way concurrent approval, and refused calls are audited (89 automated tests).
- Evaluated three ticket classifiers on 48 synthetic tickets with a held-out split: found that a keyword baseline fell from 29/30 to 11/18 on unseen tickets, against 17/18 for Claude Haiku 4.5, and reported intervals and paired tests.
