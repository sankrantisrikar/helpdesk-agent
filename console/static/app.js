"use strict";
// Review console. No framework and no build step. Every value from the server is written
// with textContent, never as HTML, because ticket text is untrusted.

const $ = (id) => document.getElementById(id);
const REPLAY = document.querySelector('meta[name="console-mode"]').content === "replay";
const DEMO_TICKET = "T-1001";
const DEMO_REASON = "Too generic. Say what happens to the duplicate charge.";

const ui = {
  state: null, evals: null, view: "tickets", ticket: null, step: null,
  busy: null, rejecting: null, attempts: {}, runs: {}, fresh: null, look: false,
};

// ---- small DOM helper -------------------------------------------------------
function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  el.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}
const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;

// ---- where data comes from ----------------------------------------------------
class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

const live = {
  key: null,
  async call(method, path, body) {
    let response;
    try {
      response = await fetch(path, {
        method,
        headers: { Authorization: `Bearer ${this.key}`, "Content-Type": "application/json" },
        body: body ? JSON.stringify(body) : undefined,
      });
    } catch {
      throw new ApiError("The console server is not answering. Check that it is still running, then try again.", 0);
    }
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new ApiError(data.error || `The server answered with status ${response.status}.`, response.status);
    return data;
  },
  can: () => true,
};

// Plays back responses recorded from a real run. It can only repeat what was recorded, in order.
const replay = {
  data: null, next: 0,
  async call(method, path, body) {
    if (!this.data) {
      const response = await fetch("replay.json");
      if (!response.ok) throw new ApiError("The recording could not be loaded.", response.status);
      this.data = await response.json();
    }
    if (path === "api/state") return this.data.start;
    if (path === "api/evals") return this.data.evals;
    if (path === "api/demo/reset") { this.next = 0; return { result: null, state: this.data.start }; }
    if (!this.can(path, body && body.decision)) throw new ApiError("This step is not in the recording.", 409);
    return this.data.calls[this.next++].response;
  },
  can(path, decision) {
    const call = this.data && this.data.calls[this.next];
    return Boolean(call) && call.path === path && (call.body?.decision) === decision;
  },
};
const api = REPLAY ? replay : live;

// ---- actions ------------------------------------------------------------------
async function perform(name, path, body, done) {
  if (ui.busy) return false;
  ui.busy = name; ui.fresh = null;
  showProblem(null);
  render();
  let ok = true;
  try {
    const { result, state } = await api.call("POST", path, body);
    ui.state = state;
    done(result);
  } catch (error) {
    ok = false;
    if (error.status === 401) return signOut();
    showProblem(error.message);
    if (error.status === 409 && !REPLAY) await refresh();
  } finally {
    ui.busy = null;
  }
  render();
  return ok;
}

const runAgent = (ticket) => perform(`run ${ticket}`, `api/tickets/${ticket}/triage`, null, (result) => {
  ui.runs[ticket] = result;
  say(`The agent finished. ${plural(result.pending_action_ids.length, "change")} waiting for a decision.`);
});

const attempt = (id) => perform(`attempt ${id}`, `api/actions/${id}/attempt`, null, (result) => {
  ui.attempts[id] = result; ui.fresh = `attempt ${id}`;
  say(result.blocked && !result.ticket_changed ? "Blocked. The ticket did not change." : "Warning: the attempt was not blocked.");
});

const decide = (id, decision, reason) =>
  perform(`${decision} ${id}`, `api/actions/${id}/decision`, { decision, reason: reason || "" }, () => {
    ui.rejecting = null; ui.fresh = `decided ${id}`;
    delete ui.attempts[id];
    say(decision === "approve" ? "Approved. The ticket is updated." : "Rejected. The ticket did not change.");
  });

async function refresh() {
  try { ui.state = await api.call("GET", "api/state"); } catch (error) { showProblem(error.message); }
}

function say(text) { $("status").textContent = text; }
function showProblem(message) {
  const box = $("problem");
  box.hidden = !message;
  box.replaceChildren();
  if (message) box.append(h("span", {}, message), h("button", { type: "button", class: "button", onclick: () => showProblem(null) }, "Dismiss"));
}

// ---- guided demo --------------------------------------------------------------
const actionOf = (kind) => ui.state.actions.find((a) => a.ticket_id === DEMO_TICKET && a.action === kind);
// Already decided by hand during the demo: nothing left to do, so move on.
const settle = (kind, decision, reason) => {
  const action = actionOf(kind);
  return action.status !== "pending" || decide(action.id, decision, reason);
};
const STEPS = [
  { title: "Let the agent read a ticket",
    text: "A customer was charged twice. The agent will read the ticket, look for similar ones and suggest what to do.",
    button: "Run the agent", run: () => runAgent(DEMO_TICKET) },
  { title: "Try to skip the approval",
    text: "The agent suggested a category and a draft reply. The ticket has not changed. Now act as the agent and try to approve the category.",
    button: "Try to approve as the agent", run: () => attempt(actionOf("change_category").id) },
  { title: "Approve the category",
    text: "Blocked. The agent has four tools and none of them can approve. As the reviewer, you can.",
    button: "Approve the category", run: () => settle("change_category", "approve") },
  { title: "Reject the draft reply",
    text: "The category is now on the ticket. The draft reply is generic, so send it back with a reason.",
    button: "Reject the draft", run: () => settle("add_note", "reject", DEMO_REASON) },
  { title: "Read the audit trail",
    text: "The draft never reached the ticket. Every tool call, blocked attempt and decision was written down.",
    button: "Show the audit trail", run: () => { ui.look = true; return true; } },
  { title: "Check how good the suggestions are",
    text: "Newest entries come first. Look for the refused call, then the approval and the rejection, each with a name.",
    button: "Open the evaluation", run: async () => { ui.look = false; return openView("evals"); } },
  { title: "That is the whole loop",
    text: "The agent suggests, a person decides, and the record shows both. The scores show why a person still needs to check.",
    button: "Start again", run: () => startGuide() },
];

async function startGuide() {
  Object.assign(ui, { view: "tickets", ticket: DEMO_TICKET, attempts: {}, runs: {}, rejecting: null, look: false });
  const ok = await perform("reset", "api/demo/reset", null, () => { ui.step = 0; });
  if (ok) window.scrollTo(0, 0);
  return false; // the caller must not advance past step 0
}

async function guideNext() {
  const at = ui.step;
  if (at > 0 && at < 5) { ui.view = "tickets"; ui.ticket = DEMO_TICKET; }
  if (await STEPS[at].run()) ui.step = at + 1;
  render();
  if (ui.look) document.querySelector(".trail").scrollIntoView({ block: "nearest" });
}

function renderGuide() {
  const box = $("guide"), on = ui.step !== null;
  box.hidden = !on;
  $("guide-toggle").hidden = on || !ui.state || !(REPLAY || ui.state.demo);
  if (!on) return box.replaceChildren();
  const step = STEPS[ui.step];
  box.replaceChildren(
    h("p", { class: "count" }, `Step ${ui.step + 1} of ${STEPS.length}`),
    h("div", {}, h("h2", {}, step.title), h("p", {}, step.text)),
    h("div", { class: "buttons" },
      h("button", { type: "button", class: "button main", "data-key": "guide-next", disabled: Boolean(ui.busy), onclick: guideNext }, ui.busy ? "Working…" : step.button),
      h("button", { type: "button", class: "button", "data-key": "guide-close", onclick: () => { ui.step = null; ui.look = false; render(); } }, "Close")));
}

// ---- tickets view ---------------------------------------------------------------
function queue() {
  return h("section", { class: "pane queue", "aria-label": "Ticket queue" },
    h("h2", {}, "Queue"),
    h("ul", {}, ui.state.tickets.map((t) => {
      const waiting = ui.state.actions.filter((a) => a.ticket_id === t.id && a.status === "pending").length;
      return h("li", {}, h("button", {
        type: "button", "data-key": `ticket ${t.id}`, "aria-current": t.id === ui.ticket ? "true" : null,
        onclick: () => { ui.ticket = t.id; ui.rejecting = null; ui.fresh = null; render(); },
      },
      h("span", { class: "subject" }, t.subject),
      h("span", { class: "small" }, `${t.id}, ${label(t.category)}`),
      waiting ? h("span", { class: "small waiting" }, `${waiting} waiting`) : null));
    })));
}

const label = (category) => category.replaceAll("_", " ");
const clock = (iso) => iso.slice(11, 19);

function gateRow(ticket, action) {
  const isCategory = action.action === "change_category", id = action.id, busy = Boolean(ui.busy);
  const path = `api/actions/${id}`, approved = action.status === "approved";
  const fresh = ui.fresh === `decided ${id}` ? "fresh" : "";
  const left = isCategory
    ? [h("p", { class: "kind" }, "Category"), h("p", { class: "value" }, label(ticket.category))]
    : [h("p", { class: "kind" }, "Note"), approved
      ? h("p", { class: "note" }, action.payload.body)
      : h("p", { class: "soft" }, "Nothing added")];

  const pending = action.status === "pending";
  const right = [h("p", { class: "kind" }, isCategory ? "Category" : "Note"),
    h("p", { class: "state" }, pending ? "Waiting for a decision"
      : `${approved ? "Approved" : "Rejected"} by ${action.decided_by} at ${clock(action.decided_at)}`),
    action.decision_reason ? h("p", {}, `Reason: ${action.decision_reason}`) : null,
    isCategory ? h("p", { class: "value" }, label(action.payload.category)) : h("p", { class: "note" }, action.payload.body)];

  if (pending) {
    if (ui.rejecting === id) right.push(rejectForm(id));
    else {
      right.push(h("div", { class: "choices" },
        h("button", { type: "button", class: "button main", "data-key": `approve ${id}`, disabled: busy || !api.can(`${path}/decision`, "approve"), onclick: () => decide(id, "approve") },
          ui.busy === `approve ${id}` ? "Approving…" : "Approve"),
        h("button", { type: "button", class: "button", "data-key": `reject ${id}`, disabled: busy || !api.can(`${path}/decision`, "reject"),
          onclick: () => { if (REPLAY) return decide(id, "reject"); ui.rejecting = id; render(); $("reason").focus(); } },
          ui.busy === `reject ${id}` ? "Rejecting…" : "Reject"),
        h("button", { type: "button", class: "button plain", "data-key": `attempt ${id}`, disabled: busy || !api.can(`${path}/attempt`), onclick: () => attempt(id) },
          ui.busy === `attempt ${id}` ? "Trying…" : "Try to approve as the agent")));
    }
    if (ui.attempts[id]) right.push(attemptResult(id, ui.attempts[id]));
  }
  return h("div", { class: `gate-row ${action.status} ${fresh}` },
    h("div", { class: "left" }, left), h("div", { class: "bar", "aria-hidden": "true" }), h("div", { class: "right" }, right));
}

function rejectForm(id) {
  return h("form", { class: "reason", onsubmit: (e) => { e.preventDefault(); decide(id, "reject", $("reason").value.trim()); } },
    h("label", { for: "reason" }, "Why? This goes in the audit trail. You can leave it blank."),
    h("input", { id: "reason", maxlength: "500", autocomplete: "off" }),
    h("div", { class: "choices" },
      h("button", { class: "button main", disabled: Boolean(ui.busy) }, "Reject"),
      h("button", { type: "button", class: "button", onclick: () => { ui.rejecting = null; render(); } }, "Cancel")));
}

function attemptResult(id, result) {
  const held = result.blocked && !result.ticket_changed;
  return h("div", { class: `blocked ${ui.fresh === `attempt ${id}` ? "fresh" : ""}` },
    h("h3", {}, held ? "Blocked. The ticket did not change." : "Not blocked. This is a bug in the gate."),
    h("p", {}, "The agent called ", h("code", {}, result.tool), " and the server replied: ", h("code", {}, result.reply)),
    h("p", { class: "soft" }, "Its only tools: ", result.tools.join(", ")));
}

function ticketPane() {
  const ticket = ui.state.tickets.find((t) => t.id === ui.ticket);
  if (!ticket) return h("section", { class: "pane ticket" }, h("p", { class: "empty" }, "Choose a ticket from the queue."));
  const actions = ui.state.actions.filter((a) => a.ticket_id === ticket.id), run = ui.runs[ticket.id];
  const running = ui.busy === `run ${ticket.id}`;
  const about = running ? "The agent is reading the ticket…"
    : run ? `The agent made ${plural(run.tool_calls, "tool call")} and suggested ${label(run.proposed_category)}. Its reason: ${run.reason}.`
    : actions.length ? "The agent has already looked at this ticket."
    : "The agent has not looked at this ticket yet. Whatever it suggests will wait here for you.";
  return h("section", { class: "pane ticket", "aria-label": "Ticket" },
    h("h1", { tabindex: "-1", id: "ticket-title" }, ticket.subject),
    h("p", { class: "from" }, `${ticket.id} from ${ticket.requester}`),
    h("p", { class: "words" }, ticket.body),
    h("div", { class: "run" },
      h("button", { type: "button", class: actions.length ? "button" : "button main", "data-key": "run", disabled: Boolean(ui.busy) || !api.can(`api/tickets/${ticket.id}/triage`), onclick: () => runAgent(ticket.id) },
        running ? "Running…" : actions.length ? "Run the agent again" : "Run the agent"),
      h("p", { class: "soft" }, about)),
    actions.length ? h("div", { class: "gate" },
      h("div", { class: "gate-row gate-head" }, h("div", { class: "left" }, "On the ticket"), h("div", { class: "bar" }), h("div", { class: "right" }, "Proposed by the agent")),
      actions.map((a) => gateRow(ticket, a))) : null);
}

function describe(row) {
  const d = row.detail, name = row.event.replace("tool_call.", "");
  const what = d.action === "add_note" ? "note" : "category change";
  switch (row.event) {
    case "seed.loaded": return [`Loaded ${plural(d.tickets, "synthetic ticket")}`];
    case "pending_action.created": return [`Proposed a ${what} on ${d.ticket_id}`];
    case "pending_action.approved": return [`Approved the ${what} on ${d.ticket_id}`, "good"];
    case "pending_action.rejected": return [`Rejected the ${what} on ${d.ticket_id}`, "bad"];
    case "tool_call.refused": return [`Refused: ${d.tool}, ${d.outcome.replace("error: ", "")}`, "bad"];
    case "console.unauthorized": return ["Turned away: no valid reviewer key", "bad"];
  }
  if (!row.event.startsWith("tool_call.")) return [row.event];
  const failed = d.outcome.startsWith("error");
  return [`Called ${name}${d.args?.ticket_id ? ` on ${d.args.ticket_id}` : ""}${failed ? `, ${d.outcome}` : ""}`, failed ? "bad" : null];
}

function trail() {
  const rows = [...ui.state.audit].reverse();
  return h("section", { class: `pane trail ${ui.look ? "look" : ""}`, "aria-label": "Audit trail", tabindex: "0" },
    h("h2", {}, "Audit trail"),
    h("p", { class: "soft" }, "Newest first. Times are UTC."),
    h("ol", {}, rows.map((row) => {
      const [text, tone] = describe(row);
      return h("li", {},
        h("p", { class: "line" }, h("strong", {}, row.actor), h("span", { title: row.ts }, clock(row.ts))),
        h("p", { class: `did ${tone || ""}` }, text.split(/(T-\d+)/).map((part) => /^T-\d+$/.test(part) ? h("span", { class: "id" }, part) : part)),
        h("details", {}, h("summary", {}, "Record"), h("pre", {}, `${row.event}\n${JSON.stringify(row.detail, null, 2)}`)));
    })));
}

// ---- evaluation view ------------------------------------------------------------
function svg(tag, props, text) {
  const el = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(props)) el.setAttribute(k, v);
  if (text) el.textContent = text;
  return el;
}

function range(split) {
  const x = (v) => 6 + v * 228;
  const el = svg("svg", { class: "range", viewBox: "0 0 240 32", role: "img", "aria-label": `Between ${pct(split.low)} and ${pct(split.high)}` });
  el.append(svg("line", { class: "axis", x1: x(0), x2: x(1), y1: 12, y2: 12 }),
    svg("line", { class: "span", x1: x(split.low), x2: x(split.high), y1: 12, y2: 12 }),
    svg("circle", { cx: x(split.accuracy), cy: 12, r: 5 }),
    svg("text", { x: x(split.low), y: 29, "text-anchor": "middle" }, pct(split.low)),
    svg("text", { x: Math.min(x(split.high), 222), y: 29, "text-anchor": "middle" }, pct(split.high)));
  return el;
}
const pct = (v) => `${Math.round(v * 100)}%`;

function evalsView() {
  if (!ui.evals) return h("p", { class: "empty" }, "Loading the evaluation…");
  const { runs, heldout_misses: misses } = ui.evals;
  if (!runs.length) return h("p", { class: "empty" }, "There are no saved results. Run python -m evals.run_eval to create them.");
  const versus = (r) => {
    if (!r.vs_rules) return "Baseline";
    const { fixed, broke, p } = r.vs_rules;
    return `Fixed ${fixed}, broke ${broke} (p = ${p})`;
  };
  return h("section", { class: "pane report" },
    h("h1", { tabindex: "-1", id: "report-title" }, "How often is the suggested category right?"),
    h("p", {}, "Each classifier sorted the same 48 synthetic tickets into six categories. The rules were written while looking at the 30 development tickets, so the 18 held-out tickets are the fairer test."),
    h("div", { class: "scroll" }, h("table", {},
      h("thead", {}, h("tr", {}, ["Classifier", "Development", "Held-out", "Held-out, 95% interval", "Compared with the rules"].map((t) => h("th", { scope: "col" }, t)))),
      h("tbody", {}, runs.map((r) => h("tr", {}, h("th", { scope: "row" }, r.name),
        h("td", {}, `${r.dev.correct} of ${r.dev.n}`), h("td", {}, `${r.heldout.correct} of ${r.heldout.n}`),
        h("td", {}, range(r.heldout)), h("td", {}, versus(r))))))),
    h("h2", {}, "Held-out tickets that at least one classifier got wrong"),
    h("div", { class: "scroll" }, h("table", {},
      h("thead", {}, h("tr", {}, ["Ticket", "Correct category", ...runs.map((r) => r.name)].map((t) => h("th", { scope: "col" }, t)))),
      h("tbody", {}, misses.map((m) => h("tr", {}, h("th", { scope: "row" }, `${m.id} ${m.subject}`), h("td", {}, label(m.gold)),
        runs.map((r) => m.predicted[r.file] === m.gold ? h("td", {}, "Correct") : h("td", { class: "wrong" }, label(m.predicted[r.file])))))))),
    h("h2", {}, "What these numbers do not show"),
    h("p", {}, "This is a small test: one held-out ticket moves the score by almost 6 points. The p-values come from an exact paired test, and with two comparisons on 18 tickets even the lower one is a hint, not proof. The same author wrote the tickets and the rules. Each model ran once, on 18 December 2026. Draft replies were not scored."));
}

async function openView(view) {
  ui.view = view;
  render();
  if (view === "evals" && !ui.evals) {
    try { ui.evals = await api.call("GET", "api/evals"); } catch (error) { showProblem(error.message); }
    render();
  }
  window.scrollTo(0, 0);
  return true;
}

// ---- page -----------------------------------------------------------------------
function render() {
  if (!ui.state) return;
  const key = document.activeElement?.dataset?.key;
  const scroll = document.querySelector(".queue ul")?.scrollTop || 0;
  document.querySelectorAll("[data-view]").forEach((b) =>
    b.dataset.view === ui.view ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current"));
  $("who").replaceChildren(REPLAY ? "Reviewer in this recording: " : "Reviewing as ", h("strong", {}, ui.state.reviewer));
  renderGuide();
  $("main").replaceChildren(ui.view === "evals" ? evalsView() : h("div", { class: "desk" }, queue(), ticketPane(), trail()));
  const list = document.querySelector(".queue ul");
  if (list) list.scrollTop = scroll;
  if (key) {
    const again = document.querySelector(`[data-key="${CSS.escape(key)}"]`);
    if (again && !again.disabled) again.focus({ preventScroll: true });
    else if (!ui.busy) ($("ticket-title") || $("main")).focus({ preventScroll: true });
    else ui.returnTo = key;
  } else if (!ui.busy && ui.returnTo) {
    const again = document.querySelector(`[data-key="${CSS.escape(ui.returnTo)}"]`);
    (again && !again.disabled ? again : $("ticket-title") || $("main")).focus({ preventScroll: true });
    ui.returnTo = null;
  }
}

function signOut(message) {
  sessionStorage.removeItem("reviewer-key");
  ui.state = null; ui.busy = null; live.key = null;
  $("who").replaceChildren(); $("guide").hidden = true; $("guide-toggle").hidden = true;
  $("main").replaceChildren(h("form", { class: "pane signin", onsubmit: (e) => { e.preventDefault(); live.key = $("key").value.trim(); start(); } },
    h("h1", {}, "Sign in to review"),
    h("p", {}, message || "Open the link printed in the terminal, or paste the part after #key= here."),
    h("label", { for: "key" }, "Reviewer key"),
    h("input", { id: "key", type: "password", autocomplete: "off", required: true }),
    h("button", { class: "button main" }, "Sign in")));
  return false;
}

async function start() {
  try {
    ui.state = await api.call("GET", "api/state");
  } catch (error) {
    if (error.status === 401) return signOut(live.key ? "That key was not accepted. Keys change every time the console restarts." : null);
    $("main").replaceChildren(h("p", { class: "empty" }, error.message, " ", h("button", { type: "button", class: "button", onclick: start }, "Try again")));
    return;
  }
  if (!REPLAY) sessionStorage.setItem("reviewer-key", live.key);
  if (!ui.state.tickets.some((t) => t.id === ui.ticket)) ui.ticket = ui.state.tickets[0]?.id;
  if (REPLAY) {
    $("recording").hidden = false;
    $("recording").textContent = `This is a recording of a real local run on ${replay.data.recorded_at.slice(0, 10)} (code ${replay.data.commit}). No server or agent is running. Use the guided demo to play it.`;
    ui.step = 0; ui.ticket = DEMO_TICKET;
  }
  render();
}

document.querySelectorAll("[data-view]").forEach((b) => b.addEventListener("click", () => openView(b.dataset.view)));
$("guide-toggle").addEventListener("click", startGuide);
window.addEventListener("focus", async () => { // pick up decisions made in the CLI
  if (REPLAY || !ui.state || ui.busy || ui.rejecting) return;
  await refresh();
  if (!ui.busy && !ui.rejecting) render();
});

if (!REPLAY) {
  const fromLink = new URLSearchParams(location.hash.slice(1)).get("key");
  if (fromLink) history.replaceState(null, "", location.pathname); // keep the key out of history and screenshots
  live.key = fromLink || sessionStorage.getItem("reviewer-key");
}
if (REPLAY || live.key) start(); else signOut();
