# ADR 001: How the agent's writes get approved

Status: accepted for the prototype. Date: 2026-12-17.

## Context

The agent needs to change ticket categories and add draft replies. The team does not want unsupervised writes to the system of record. The agent may be driven by an LLM, so its behaviour cannot be fully predicted, and ticket text may contain instructions aimed at the model.

Requirements:

- No write reaches a ticket without a human decision.
- The agent cannot approve its own proposals.
- Every tool call, proposal and decision is recorded with actor and time.
- The design must still hold if the classifier is swapped for an LLM.

## Options considered

### Option 1: Direct write tools, with a prompt telling the agent to ask first

The server exposes `add_note` and `change_category` that write immediately. The agent is instructed to confirm with a person before calling them.

- Good: least code. Fastest path for the user.
- Bad: the control is a sentence in a prompt. A prompt injection in a ticket, or a model mistake, results in a real write.
- Bad: cannot be tested as a guarantee.

### Option 2: Confirmation in the client (host prompts the user on each tool call)

The server exposes direct write tools. The MCP client asks a person to confirm each call before sending it.

- Good: familiar pattern in desktop MCP hosts. No queue to manage.
- Bad: the guarantee lives in the client. A different client, or a headless batch run, has no gate.
- Bad: the person must be present while the agent runs. No batch review.
- Bad: the server has no record of who approved.

### Option 3: Approve tool on the same server, restricted by role

Writes create pending actions. The server also exposes `approve_action`, callable only with a reviewer credential.

- Good: one interface for everything. Easy to build a UI on top.
- Bad: the approve capability is one misconfigured credential away from the agent.
- Bad: the stdio transport used here has no per-caller identity, so the restriction could not be enforced in this prototype.

### Option 4: Pending actions with out-of-band approval (chosen)

Write tools never write. They validate input, insert a pending action and return its id. Approval exists only in a separate CLI that talks to the store. The MCP server has no approve tool.

- Good: the guarantee is structural. The agent's interface contains no path to an applied write.
- Good: testable. Tests assert the ticket is unchanged until a decision, and that the server lists exactly four tools.
- Good: works the same for the rules classifier, an LLM, or any other MCP client.
- Good: review can happen later and in batches.
- Bad: slower. Every write waits for a person.
- Bad: a queue to manage. Proposals can go stale or pile up.
- Bad: two entry points to operate (server and CLI).

### Option 5: Auto-approve low-risk writes by policy

As option 4, but a policy applies some actions without review, for example category changes above a confidence threshold.

- Good: reduces reviewer load.
- Bad: needs evidence that the threshold is safe. The rules baseline scores 0.611 on held-out tickets, and the LLM adapter has not been run. There is no basis for a threshold yet.

## Decision

Option 4.

The main reason: the team's concern is unsupervised writes, and option 4 is the only one where the control does not depend on the agent, the prompt or the client behaving well. The cost is reviewer time, which is acceptable for a pilot.

Supporting choices:

- Approval, the write and the audit row commit in one SQLite transaction. An approved action is always applied, and an applied action is always logged.
- The decision first claims the row with `UPDATE ... WHERE status = 'pending'`. A second decision on the same action fails.
- Validation runs when the proposal is made, so reviewers do not see proposals for unknown tickets or invalid categories.
- All storage sits in `helpdesk/store.py`. The gate logic sits in `helpdesk/service.py`. A Jira or Postgres adapter would replace the store only.

## Consequences and known gaps

- The approver name is self-declared on the CLI. This records intent, not identity.
- The gate protects the MCP boundary. A process with database file access can bypass it. In a real deployment the agent must not hold database credentials.
- There is no staleness check. A proposal approved after the ticket has changed is applied as written.
- There is no edit step. Reviewers approve or reject.

The first point changed later: see ADR 002.

## What to revisit

- **Option 5**, once there is measured precision per category on a larger blind held-out set and data on how often reviewers reject proposals.
- **Option 3**, if the server moves to an HTTP transport with authenticated callers and reviewers need a UI.
- **Reviewer identity**: replace `--approver` with SSO or signed tokens.
- **Staleness**: store the ticket `updated_at` with each proposal and refuse to apply if it changed.
- **Expiry**: reject proposals automatically after a set age.

# ADR 002: How the review console keeps the gate closed

Status: accepted. Date: 2026-12-23.

## Context

The CLI shows a proposal without the ticket it is about, so a reviewer has to look that up separately. A page can show both side by side. (This is my judgement. It has not been tested with real reviewers.) But a page needs an HTTP server, and an HTTP route that can approve is exactly what ADR 001 kept away from the agent. The agent runs on the same computer, so "it only listens on localhost" is not a control.

## Decision

A separate local process (`console/`) serves the page and the decision route. The MCP server is unchanged and still has four tools.

- **Every API route needs a reviewer key.** The console makes one random key per reviewer at startup and prints it once, in a link. Keys are never stored and never passed to the agent or the MCP server.
- **The approver name comes from the key.** A name in the request is ignored. This is stronger than the CLI, where `--approver` is self-declared.
- **A requester cannot decide its own proposal.** The store enforces this, so it holds for the console and the CLI.
- **The key sits after `#` in the link.** Browsers do not send that part to servers. The page removes it from the address bar at once.
- **Only local host names are accepted,** which stops a web page from reaching the console through DNS rebinding. The key travels in a header, not a cookie, so another site cannot make the browser send it.
- **Ticket text is written as text, never as HTML,** and the content security policy blocks inline scripts.
- **"Try to approve as the agent" is a real attempt.** It opens an MCP session with the agent's rights, calls `approve_action` and shows the server's reply. It is not a scripted message.

## Why this stack

Starlette and Uvicorn are already installed by the `mcp` package, so the console adds no runtime dependency. The page is plain HTML, CSS and JavaScript with no build step. A framework would add a toolchain for one screen.

## Changes to the gate made at the same time

- **Identical waiting proposals are merged.** A tool call can time out after the server has queued the write. Without this, a retry would queue it twice. The check and the insert share one write lock.
- **Tool calls time out** after 30 seconds, so a stuck server cannot hang the agent.
- **Refused calls are audited.** The MCP library rejects unknown tools and wrong argument types before any tool code runs. Those calls used to leave no trace. Only the tool name and argument names are stored, cut short, because the caller controls them.

## Known gaps

- The console and the agent share one SQLite file and one user account. A process that can write to that file can bypass everything here. Separate accounts or a real database with separate credentials would fix it.
- An agent that could read the reviewer's terminal or browser could read the key.
- There is no key expiry other than restarting the console, and no rate limit.
