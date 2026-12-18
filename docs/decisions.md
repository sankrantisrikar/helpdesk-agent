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

## What to revisit

- **Option 5**, once there is measured precision per category on a larger blind held-out set and data on how often reviewers reject proposals.
- **Option 3**, if the server moves to an HTTP transport with authenticated callers and reviewers need a UI.
- **Reviewer identity**: replace `--approver` with SSO or signed tokens.
- **Staleness**: store the ticket `updated_at` with each proposal and refuse to apply if it changed.
- **Expiry**: reject proposals automatically after a set age.
