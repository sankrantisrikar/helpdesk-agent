# Discovery notes

**This is a synthetic scenario.** There is no real customer, no real team and no real interview behind this document. It shows how I would frame the problem before building. Every statement about the team is an assumption to validate, not a finding.

## Who the user is

Two roles in a fictional support team:

- **The support agent (human).** Works a shared queue. Reads each new ticket, sets a category, writes a first reply.
- **The support manager.** Owns the helpdesk as the system of record. Answers for anything wrong that goes out to a customer.

The buyer is the manager. The daily user is the support agent, who becomes the reviewer.

## What they do today (assumed)

1. A ticket arrives without a category.
2. A person reads it and picks one of six categories: billing, outage, account_access, hardware, cancellation, general.
3. The category decides which sub-team sees the ticket.
4. The person writes a first reply, often from a saved template.

Assumed pain points:

- Triage is repetitive and takes time away from solving problems.
- Wrong categories send tickets to the wrong sub-team and cause delay.
- Outage tickets look like account or billing tickets at first and are spotted late.

## What they are afraid of

- An agent that sends or records something wrong with nobody looking.
- No record of what the agent did or why.
- An agent that can approve its own work.

This fear shapes the design more than the triage task does. See `decisions.md`.

## Success metrics

These are proposed measures. None has been measured with a real team.

| Metric | How to measure | Status |
|---|---|---|
| Classification accuracy on held-out tickets | `evals/run_eval.py` | Measured. Rules 11/18, GPT-4.1 nano 14/18, Claude Haiku 4.5 17/18. See `benchmarks.md`. |
| Share of agent proposals approved without change | approved / decided, from `pending_actions` | Not yet run. Needs real reviewers. |
| Writes applied without a human decision | count from `audit_log` | Must be zero by design. Covered by tests. |
| Time from ticket arrival to first reply | helpdesk timestamps | Not yet run. Needs a real queue. |
| Reviewer time per proposal | observation or timestamps | Not yet run. |

## Assumptions to validate

- Six categories are enough. Real teams often have more, and they change.
- One category per ticket. Several eval tickets contain two requests, so this may be wrong.
- Reviewers will accept a separate console or CLI for a pilot. A real team would want this inside their helpdesk UI.
- Ticket text is in English.
- Tickets contain no data that must stay out of a third-party model. This needs a check with the team's security owner before the LLM adapter is used on real tickets.
- The labelling rule used in the eval set (label by the main action the customer needs) matches how the team routes tickets.

## Questions I would ask in a first meeting

- What happened the last time a ticket went to the wrong team?
- Who is allowed to change a category today? Who is allowed to reply?
- Which mistake is worse: a wrong category or a wrong reply?
- How many proposals per hour can a reviewer realistically check?
- What would make you turn the agent off?
