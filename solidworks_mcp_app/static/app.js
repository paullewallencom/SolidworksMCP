/*
 * SolidworksMCP Desktop - client
 *
 * The window is a thin renderer over the event stream the agent produces.
 * It keeps no conversation state of its own: the transcript on screen is
 * built from the events as they arrive, and the authoritative history lives
 * in the Python process. That is why a reload starts a clean view of the
 * same session rather than a stale copy of it.
 *
 * The one piece of real logic here is the approval card, because that is the
 * only place the user is in the loop rather than watching it.
 */

const $ = (id) => document.getElementById(id);

const transcript = $("transcript");
const input = $("input");
const sendButton = $("send");
const stopButton = $("stop");

let streaming = null;      // AbortController for the running turn
let settings = null;
let currentTurn = null;    // DOM nodes for the assistant message in progress

/* --- helpers ----------------------------------------------------------- */

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function atBottom() {
  return transcript.scrollHeight - transcript.scrollTop
       - transcript.clientHeight < 80;
}

function scroll(force) {
  // Following the stream is helpful until the user scrolls up to read
  // something, at which point yanking them back is not.
  if (force || atBottom()) transcript.scrollTop = transcript.scrollHeight;
}

function clearWelcome() {
  const welcome = $("welcome");
  if (welcome) welcome.remove();
}

async function api(path, options) {
  const response = await fetch(path, options);
  if (!response.ok) throw new Error(`${path}: ${response.status}`);
  return response.json();
}

async function post(path, body) {
  return api(path, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(body || {}),
  });
}

/* --- transcript -------------------------------------------------------- */

function addMessage(role, text) {
  clearWelcome();
  const message = element("div", `msg ${role}`);
  message.appendChild(element("div", "avatar", role === "user" ? "You" : "SW"));
  const body = element("div", "body");
  const content = element("div", "text", text || "");
  body.appendChild(content);
  message.appendChild(body);
  transcript.appendChild(message);
  scroll(true);
  return {message, body, content};
}

function addNotice(text) {
  clearWelcome();
  transcript.appendChild(element("div", "notice", text));
  scroll(true);
}

function startAssistantTurn() {
  const nodes = addMessage("assistant", "");
  currentTurn = {
    body: nodes.body,
    text: nodes.content,
    thinking: null,
    tools: new Map(),
  };
  return currentTurn;
}

function thinkingPane() {
  if (!currentTurn) startAssistantTurn();
  if (!currentTurn.thinking) {
    const pane = element("div", "thinking");
    currentTurn.body.insertBefore(pane, currentTurn.text);
    currentTurn.thinking = pane;
  }
  return currentTurn.thinking;
}

/* A tool call is a card that fills in as the call progresses: requested,
 * waiting for approval, running, and finally its result. */
function toolCard(event) {
  if (!currentTurn) startAssistantTurn();
  const card = element("div", `tool ${event.risk || "read"}`);
  const head = element("div", "tool-head");
  head.appendChild(element("span", "tool-icon"));
  head.appendChild(element("span", "tool-name", event.name));
  const stateNode = element("span", "tool-state", "requested");
  head.appendChild(stateNode);
  card.appendChild(head);

  const body = element("div", "tool-body");
  const args = JSON.stringify(event.input || {}, null, 2);
  body.appendChild(element("pre", null, args === "{}" ? "(no arguments)" : args));
  body.classList.add("hidden");
  card.appendChild(body);

  // Arguments are hidden by default: the name and the one-line result are
  // what a user reads, and the full input matters only when checking.
  head.addEventListener("click", () => body.classList.toggle("hidden"));

  const summary = element("div", "tool-summary");
  summary.classList.add("hidden");
  card.appendChild(summary);

  currentTurn.body.insertBefore(card, currentTurn.text);
  currentTurn.tools.set(event.id, {card, stateNode, body, summary});
  scroll();
  return currentTurn.tools.get(event.id);
}

function askApproval(event, entry) {
  entry.card.classList.add("waiting");
  entry.stateNode.textContent = "needs approval";
  entry.body.classList.remove("hidden");

  const bar = element("div", "approval");
  bar.appendChild(element("span",
    event.risk === "high"
      ? "This changes the model and cannot be undone from here."
      : "This changes the model."));
  const approve = element("button", "approve", "Run");
  const deny = element("button", "deny", "Skip");
  bar.appendChild(approve);
  bar.appendChild(deny);
  entry.card.appendChild(bar);
  scroll(true);

  const answer = async (approved) => {
    approve.disabled = true;
    deny.disabled = true;
    await post("/api/approve", {id: event.id, approved});
    bar.remove();
  };
  approve.addEventListener("click", () => answer(true));
  deny.addEventListener("click", () => answer(false));
}

/* --- events ------------------------------------------------------------ */

/* An approval can be settled by this window, by another one, or by the turn
 * being abandoned, so the card is cleaned up from the event rather than from
 * the click that may never come. */
function settleApproval(id, state) {
  const entry = currentTurn && currentTurn.tools.get(id);
  if (!entry) return;
  entry.card.classList.remove("waiting");
  const bar = entry.card.querySelector(".approval");
  if (bar) bar.remove();
  if (state) entry.stateNode.textContent = state;
}

function handle(event) {
  switch (event.type) {
    case "effort": {
      const badge = $("effort-badge");
      badge.classList.remove("hidden");
      badge.textContent = event.automatic
        ? `effort: ${event.level} (auto)` : `effort: ${event.level}`;
      badge.title = (event.reasons || []).join(" · ");
      break;
    }
    case "turn_start":
      if (event.round === 1) startAssistantTurn();
      break;
    case "thinking_delta":
      thinkingPane().textContent += event.text;
      scroll();
      break;
    case "text_delta":
      if (!currentTurn) startAssistantTurn();
      if (currentTurn.thinking) currentTurn.thinking.classList.add("done");
      currentTurn.text.textContent += event.text;
      scroll();
      break;
    case "tool_call": {
      const entry = toolCard(event);
      if (event.needs_approval) askApproval(event, entry);
      break;
    }
    case "tool_approved":
      settleApproval(event.id, null);
      break;
    case "tool_denied":
      settleApproval(event.id, "skipped");
      break;
    case "tool_running": {
      const entry = currentTurn && currentTurn.tools.get(event.id);
      if (entry) entry.stateNode.textContent = "running…";
      break;
    }
    case "tool_result": {
      const entry = currentTurn && currentTurn.tools.get(event.id);
      if (!entry) break;
      entry.card.classList.remove("waiting");
      entry.card.classList.add(event.ok ? "ok" : "failed");
      entry.stateNode.textContent = event.ok ? "done" : "failed";
      entry.summary.textContent = event.summary || "";
      entry.summary.classList.remove("hidden");
      // A call that worked is summed up in one line; a call that failed is
      // opened, because the arguments are what the user needs to look at.
      entry.body.classList.toggle("hidden", event.ok);
      if (event.detail) {
        const detail = element("pre", null, event.detail);
        entry.body.appendChild(detail);
      }
      refreshDocument();
      scroll();
      break;
    }
    case "usage":
      $("usage-meta").textContent =
        `${event.input_tokens} in · ${event.output_tokens} out`;
      break;
    case "rate_limit": {
      // Only the Claude Code backend reports this, and it is the number that
      // decides whether the next message will be answered at all.
      const used = typeof event.utilization === "number"
        ? ` · ${Math.round(event.utilization)}% of the plan used` : "";
      const resets = event.resets_at ? ` · resets ${event.resets_at}` : "";
      addNotice(`Plan limit ${event.status || "reached"}${used}${resets}.`);
      break;
    }
    case "cancelled":
      addNotice("Stopped.");
      break;
    case "error":
      addNotice(event.message);
      break;
    default:
      break;
  }
}

/* The stream is newline-delimited SSE over a POST, so it is read by hand
 * rather than with EventSource, which can only issue GETs. */
async function readStream(response) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let handled = 0;
  for (;;) {
    const {value, done} = await reader.read();
    if (done) break;
    // The server ends every line with CRLF, which the spec allows and which
    // a parser splitting on a bare blank line never finds: the buffer then
    // grows for the whole turn and not one event is handled. Line endings
    // are normalised before anything is split.
    buffer += decoder.decode(value, {stream: true}).replace(/\r\n/g, "\n");
    let split;
    while ((split = buffer.indexOf("\n\n")) >= 0) {
      const chunk = buffer.slice(0, split);
      buffer = buffer.slice(split + 2);
      for (const line of chunk.split("\n")) {
        if (!line.startsWith("data:")) continue;
        const payload = line.slice(5).trim();
        if (!payload) continue;
        try {
          handle(JSON.parse(payload));
          handled += 1;
        } catch (error) {
          console.error("bad event", payload, error);
        }
      }
    }
  }
  // A turn that produced nothing readable is a failure of this parser or of
  // the framing it expects, and silence is the worst way to report it.
  if (!handled) {
    addNotice("The reply could not be read. Nothing in the stream parsed as "
            + "an event.");
  }
}

/* --- sending ----------------------------------------------------------- */

function setBusy(busy) {
  sendButton.classList.toggle("hidden", busy);
  stopButton.classList.toggle("hidden", !busy);
  input.disabled = false;
}

async function send() {
  const text = input.value.trim();
  if (!text || streaming) return;
  addMessage("user", text);
  input.value = "";
  input.style.height = "auto";
  currentTurn = null;
  setBusy(true);

  streaming = new AbortController();
  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({message: text}),
      signal: streaming.signal,
    });
    if (!response.ok) throw new Error(`chat: ${response.status}`);
    await readStream(response);
  } catch (error) {
    if (error.name !== "AbortError") addNotice(String(error));
  } finally {
    streaming = null;
    setBusy(false);
    refreshDocument(true);
  }
}

async function stop() {
  await post("/api/cancel");
  if (streaming) streaming.abort();
}

/* --- status ------------------------------------------------------------ */

function applySettings(data) {
  settings = data;

  const backends = $("backend-select");
  backends.innerHTML = "";
  for (const backend of data.backends || []) {
    const option = element("option", null, backend.label);
    option.value = backend.id;
    option.title = backend.note || "";
    backends.appendChild(option);
  }
  backends.value = data.backend;
  const chosen = (data.backends || []).find((b) => b.id === data.backend);
  $("backend-hint").textContent = chosen ? chosen.note : "";
  // The key only matters to the API backend, so the panel is out of the way
  // when the Claude Code login is what pays for the session.
  $("key-block").classList.toggle("hidden", data.backend !== "api");

  const models = $("model-select");
  models.innerHTML = "";
  const ids = new Set();
  for (const model of data.models || []) {
    ids.add(model.id);
    const option = element("option", null, model.label);
    option.value = model.id;
    option.title = model.note || "";
    models.appendChild(option);
  }
  if (data.model && !ids.has(data.model)) {
    const option = element("option", null, data.model);
    option.value = data.model;
    models.appendChild(option);
  }
  models.value = data.model;

  const effort = $("effort-select");
  effort.innerHTML = "";
  for (const level of data.effort_choices || []) {
    const option = element("option", null,
      level === "auto" ? "Automatic" : level);
    option.value = level;
    effort.appendChild(option);
  }
  effort.value = data.effort;

  $("auto-approve").checked = !!data.auto_approve;
  $("prompt-extra").value = data.system_prompt_extra || "";
  $("key-state").textContent = data.has_api_key
    ? `Key loaded from ${data.api_key_source}.`
    : "No key. Set ANTHROPIC_API_KEY or paste one below.";
  $("conventions-title").className =
    data.backend === "api" ? "panel-title spaced" : "panel-title";
}

function applyStatus(data) {
  applySettings(data.settings);
  const dot = $("connection-dot");
  const text = $("connection-text");
  const cad = data.solidworks || {};

  // Two things can be down and they mean different things: the MCP server
  // failing to start is a problem with this application, while SOLIDWORKS
  // not answering usually means it simply is not open yet.
  if (!data.server.connected) {
    dot.className = "dot offline";
    text.textContent = data.server.error || "MCP server not running";
  } else if (cad.connected) {
    dot.className = "dot online";
    text.textContent = "SOLIDWORKS connected";
  } else {
    dot.className = "dot busy";
    text.textContent = cad.message || "SOLIDWORKS not connected";
  }
  text.title = `MCP server ${data.server.info.version || ""}`.trim();
  $("tool-count").textContent = `${data.server.tool_count} tools`;
}

async function refreshStatus() {
  try {
    applyStatus(await api("/api/status"));
  } catch (error) {
    console.error(error);
  }
}

async function refreshDocument(force) {
  try {
    const data = await api(`/api/document${force ? "?force=true" : ""}`);
    const document_ = data.document || {};
    const name = document_.title || document_.name || document_.document;
    $("document-name").textContent = name
      ? `${name}${document_.type ? " · " + document_.type : ""}`
      : "No document";
  } catch (error) {
    $("document-name").textContent = "No document";
  }
}

/* --- wiring ------------------------------------------------------------ */

sendButton.addEventListener("click", send);
stopButton.addEventListener("click", stop);

input.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    send();
  }
});

input.addEventListener("input", () => {
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 180) + "px";
});

document.addEventListener("click", (event) => {
  if (!event.target.classList.contains("example")) return;
  input.value = event.target.textContent;
  input.focus();
});

$("new-chat").addEventListener("click", async () => {
  await post("/api/reset");
  transcript.innerHTML = "";
  currentTurn = null;
  $("usage-meta").textContent = "";
  $("effort-badge").classList.add("hidden");
  location.reload();
});

$("reconnect").addEventListener("click", async () => {
  $("connection-text").textContent = "Reconnecting…";
  $("connection-dot").className = "dot busy";
  applyStatus(await post("/api/reconnect"));
  refreshDocument(true);
});

$("backend-select").addEventListener("change", (event) =>
  post("/api/settings", {backend: event.target.value}).then(applySettings));

$("model-select").addEventListener("change", (event) =>
  post("/api/settings", {model: event.target.value}).then(applySettings));

$("effort-select").addEventListener("change", (event) =>
  post("/api/settings", {effort: event.target.value}).then(applySettings));

$("auto-approve").addEventListener("change", (event) =>
  post("/api/settings", {auto_approve: event.target.checked})
    .then(applySettings));

$("save-key").addEventListener("click", async () => {
  const field = $("api-key");
  const value = field.value.trim();
  if (!value) return;
  applySettings(await post("/api/settings", {api_key: value}));
  field.value = "";
});

$("save-extra").addEventListener("click", async () => {
  applySettings(await post("/api/settings",
    {system_prompt_extra: $("prompt-extra").value}));
});

refreshStatus();
refreshDocument(true);
setInterval(refreshDocument, 8000);
input.focus();
