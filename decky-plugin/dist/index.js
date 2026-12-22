const manifest = {"name": "Rory"};
const API_VERSION = 2;
const internalAPIConnection = window.__DECKY_SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED_deckyLoaderAPIInit;
if (!internalAPIConnection) {
  throw new Error("[@decky/api]: Failed to connect to the loader as the loader API was not initialized.");
}
let api;
try {
  api = internalAPIConnection.connect(API_VERSION, manifest.name);
} catch (error) {
  api = internalAPIConnection.connect(1, manifest.name);
}
const callable = api.callable;
const toaster = api.toaster;
const definePlugin = (fn) => (...args) => fn(...args);
const DFL = window.DFL;
const { ButtonItem, DropdownItem, PanelSection, PanelSectionRow, ToggleField, TextField, Focusable, staticClasses } = DFL;
const { Component, createElement: h, useEffect, useState } = window.SP_REACT;

const rpc = {
  status: callable("status"),
  nextEvents: callable("next_events"),
  setConfig: callable("set_config"),
  models: callable("models"),
  learnPtt: callable("learn_ptt"),
  cancel: callable("cancel"),
  listen: callable("listen"),
  say: callable("say"),
  requests: callable("requests"),
  request: callable("request"),
  learned: callable("learned"),
  learnedDelete: callable("learned_delete"),
  learnedRun: callable("learned_run"),
  watchStart: callable("watch_start"),
  watchEnd: callable("watch_end"),
  watchExplain: callable("watch_explain"),
  watchClear: callable("watch_clear"),
  setupStatus: callable("setup_status"),
  setupStart: callable("setup_start"),
  tasks: callable("tasks"),
  task: callable("task"),
  approve: callable("approve"),
  initialize: callable("initialize"),
  discovery: callable("discovery"),
  memory: callable("memory"),
  memoryChange: callable("memory_change"),
  help: callable("help"),
  setupQuestions: callable("setup_questions"),
  setupAnswer: callable("setup_answer"),
  knows: callable("knows"),
  gaps: callable("gaps"),
  reminders: callable("reminders"),
  reminderCancel: callable("reminder_cancel"),
  saved: callable("saved"),
  savedDelete: callable("saved_delete"),
  notes: callable("notes"),
  noteSave: callable("note_save"),
  noteDelete: callable("note_delete"),
  noteShow: callable("note_show"),
  voiceTry: callable("voice_try"),
  noteHide: callable("note_hide"),
  cloudStatus: callable("cloud_status"),
  cloudSet: callable("cloud_set"),
  cloudLogin: callable("cloud_login"),
  cloudLogout: callable("cloud_logout"),
};
const titleClass = staticClasses && staticClasses.Title ? staticClasses.Title : "";

const STAGE = {
  listening: { label: "Listening", color: "#ff4d4d" },
  transcribing: { label: "Hearing", color: "#f5b334" },
  thinking: { label: "Thinking", color: "#6aa0ff" },
  acting: { label: "Working", color: "#6aa0ff" },
  looking: { label: "Looking", color: "#b07fff" },
  speaking: { label: "Speaking", color: "#4dccbf" },
  done: { label: "Done", color: "#4dd173" },
  failed: { label: "Failed", color: "#ff4d4d" },
};

function sleep(ms) { return new Promise((resolve) => window.setTimeout(resolve, ms)); }

function toast(title, body, duration) {
  try {
    if (toaster && toaster.toast) toaster.toast({ title, body, duration: duration || 3500 });
  } catch (error) {
    console.error("Rory toast", error);
  }
}

// ------------------------------------------------------------------ toasts (fallback only)
// The progress pill (HUD) shows progress over games. Toasts are used only when the HUD is
// off or could not start: one when a task starts, one with its result.
let looping = false;
let stopLoop = false;
let lastId = -1;
let hudVisible = true;
const toasted = {};

async function eventLoop() {
  if (looping) return;
  looping = true;
  stopLoop = false;
  while (!stopLoop) {
    try {
      if (lastId < 0) {
        const st = await rpc.status();
        lastId = st && st.ok ? st.data.last_id : -1;
        if (st && st.ok) hudVisible = !!st.data.hud_visible;
        if (lastId < 0) { await sleep(10000); continue; }
      }
      const res = await rpc.nextEvents(lastId);
      if (!res || !res.ok) { lastId = -1; await sleep(10000); continue; }
      for (const ev of res.data.events) {
        lastId = Math.max(lastId, ev.id);
        if (ev.kind !== "task" || hudVisible) continue;
        const key = String(ev.task);
        if (ev.finished) {
          if (toasted[key] !== "end") toast(ev.stage === "done" ? "Rory" : "Rory · failed", ev.detail || ev.title || "");
          toasted[key] = "end";
        } else if (!toasted[key] && ev.title) {
          toast("Rory", "→ " + ev.title, 2500);
          toasted[key] = "start";
        }
      }
    } catch (error) {
      console.error("Rory events", error);
      await sleep(5000);
    }
  }
  looping = false;
}

// ------------------------------------------------------------------ small building blocks
class Boundary extends Component {
  constructor(props) { super(props); this.state = { error: null }; }
  static getDerivedStateFromError(error) { return { error: error instanceof Error ? error.message : String(error) }; }
  render() {
    if (this.state.error) {
      return h(PanelSection, { title: "Rory" },
        h(PanelSectionRow, null, h("div", null, "The panel failed: " + this.state.error)));
    }
    return this.props.children;
  }
}

const ICON_DOTS = [[7.5,1.5,0.29],[8.5,1.5,0.29],[6.5,2.5,0.43],[7.5,2.5,0.5],[8.5,2.5,0.5],[9.5,2.5,0.43],[5.5,3.5,0.26],[6.5,3.5,0.5],[7.5,3.5,0.5],[8.5,3.5,0.5],[9.5,3.5,0.5],[10.5,3.5,0.26],[5.5,4.5,0.28],[6.5,4.5,0.5],[7.5,4.5,0.5],[8.5,4.5,0.5],[9.5,4.5,0.5],[10.5,4.5,0.28],[5.5,5.5,0.28],[6.5,5.5,0.5],[7.5,5.5,0.5],[8.5,5.5,0.5],[9.5,5.5,0.5],[10.5,5.5,0.28],[5.5,6.5,0.26],[6.5,6.5,0.5],[7.5,6.5,0.5],[8.5,6.5,0.5],[9.5,6.5,0.5],[10.5,6.5,0.26],[6.5,7.5,0.41],[7.5,7.5,0.5],[8.5,7.5,0.5],[9.5,7.5,0.41],[3.5,8.5,0.3],[4.5,8.5,0.28],[7.5,8.5,0.27],[8.5,8.5,0.27],[11.5,8.5,0.29],[12.5,8.5,0.28],[3.5,9.5,0.29],[4.5,9.5,0.41],[11.5,9.5,0.42],[12.5,9.5,0.27],[4.5,10.5,0.41],[5.5,10.5,0.37],[10.5,10.5,0.39],[11.5,10.5,0.4],[5.5,11.5,0.36],[6.5,11.5,0.46],[7.5,11.5,0.44],[8.5,11.5,0.45],[9.5,11.5,0.46],[10.5,11.5,0.35],[7.5,12.5,0.38],[8.5,12.5,0.36],[5.5,13.5,0.29],[6.5,13.5,0.38],[7.5,13.5,0.45],[8.5,13.5,0.44],[9.5,13.5,0.38],[10.5,13.5,0.29],[5.5,14.5,0.25],[6.5,14.5,0.32],[7.5,14.5,0.32],[8.5,14.5,0.32],[9.5,14.5,0.32],[10.5,14.5,0.25]];
function Icon() {
  return h("svg", { viewBox: "0 0 16 16", width: "1em", height: "1em", fill: "currentColor" },
    ICON_DOTS.map((d, i) => h("circle", { key: i, cx: d[0], cy: d[1], r: d[2] })));
}

function Text(props) {
  return h(PanelSectionRow, null,
    h("div", { style: { fontSize: "12px", lineHeight: "16px", opacity: props.dim ? 0.7 : 1, wordBreak: "break-word", ...(props.style || {}) } }, props.children));
}

function Button(props) {
  return h(PanelSectionRow, null,
    h(ButtonItem, { layout: "below", disabled: !!props.disabled, onClick: props.onClick, description: props.description }, props.children));
}

function Toggle(props) {
  return h(PanelSectionRow, null,
    h(ToggleField, { label: props.label, description: props.description, checked: !!props.checked, onChange: props.onChange }));
}

function Dot(props) {
  return h("span", { style: { display: "inline-block", width: "10px", height: "10px", borderRadius: "5px", marginRight: "8px",
    background: props.color, boxShadow: props.glow ? `0 0 8px ${props.color}` : "none", flex: "0 0 auto" } });
}

function BackHeader(props) {
  return h(PanelSection, { title: props.title },
    h(Button, { onClick: props.onBack }, "← Back"));
}

function seconds(value) {
  if (value === undefined || value === null) return "";
  return value < 10 ? `${Number(value).toFixed(2)} s` : `${Math.round(value)} s`;
}

// ------------------------------------------------------------------ first-run setup
const SETUP_NOTE = "Downloads the speech models (250 MB), Ollama (1.7 GB, skipped if you already have it) and the language models that fit this PC (3 to 10 GB). Runs in the background; you can close this panel.";

function SetupPanel(props) {
  const [setup, setSetup] = useState(null);
  const [busy, setBusy] = useState(false);
  const poll = async () => {
    try {
      const res = await rpc.setupStatus();
      if (res && res.ok) setSetup(res.data);
      if (res && res.ok && res.data.done && props.onDone) props.onDone();
    } catch (err) { console.error("Rory setup", err); }
  };
  useEffect(() => {
    poll();
    const timer = window.setInterval(poll, 1000);
    return () => window.clearInterval(timer);
  }, []);
  const start = async () => {
    setBusy(true);
    try { await rpc.setupStart(); await poll(); } finally { setBusy(false); }
  };
  const running = setup && setup.running;
  const steps = setup && setup.steps ? setup.steps.length : 0;
  const pct = setup && typeof setup.progress === "number" ? Math.round(setup.progress * 100) : 0;
  return h(PanelSection, { title: "Setup" },
    h(Text, null, props.reason || "Rory is not set up on this PC yet."),
    h(Text, { dim: true }, SETUP_NOTE),
    running ? h(Text, null, `Step ${(setup.step || 0) + 1} of ${steps}: ${setup.label} (${pct}%)`) : null,
    running && setup.detail ? h(Text, { dim: true }, setup.detail) : null,
    setup && setup.error ? h(Text, null, "⚠ " + setup.error) : null,
    setup && setup.done ? h(Text, null, "Setup finished. Starting the service…") : null,
    running ? null : h(Button, { disabled: busy, onClick: start }, setup && setup.started ? "Continue setup" : "Set up Rory"));
}

// ------------------------------------------------------------------ main page
function TaskLine(props) {
  const st = props.st;
  const task = st.task;
  if (st.listening) {
    return h(Text, { style: { display: "flex", alignItems: "center", fontWeight: "bold", color: STAGE.listening.color } },
      h(Dot, { color: STAGE.listening.color, glow: true }), "Listening…");
  }
  if (!task) return h(Text, { dim: true }, "Ready. Press your talk button, say “Hey Rory”, or type below.");
  const info = STAGE[task.stage] || { label: task.stage || "Working", color: "#999" };
  const step = task.steps ? ` · ${task.step}/${task.steps}` : "";
  return h(PanelSectionRow, null,
    h("div", { style: { fontSize: "12px", lineHeight: "16px" } },
      h("div", { style: { display: "flex", alignItems: "center", fontWeight: "bold" } },
        h(Dot, { color: info.color, glow: !task.finished }), `${info.label}${step}`),
      task.title ? h("div", { style: { marginTop: "4px" } }, `“${task.title}”`) : null,
      task.detail ? h("div", { style: { opacity: 0.75, marginTop: "2px", wordBreak: "break-word" } }, task.detail) : null));
}

function CommandBox(props) {
  const [text, setText] = useState("");
  const [sending, setSending] = useState(false);
  const send = async () => {
    const value = text.trim();
    if (!value) return;
    setSending(true);
    try {
      const res = await rpc.say(value);
      if (res && res.ok) setText("");
      else toast("Rory", (res && res.error) || "Could not send the command.");
    } finally { setSending(false); props.onSent && props.onSent(); }
  };
  return h("div", null,
    h(PanelSectionRow, null,
      h(TextField, {
        label: "Type a command",
        value: text,
        disabled: sending,
        onChange: (e) => setText(e && e.target ? e.target.value : String(e || "")),
        onKeyDown: (e) => { if (e && e.key === "Enter") send(); },
      })),
    h(Button, { disabled: sending || !text.trim(), onClick: send }, sending ? "Sending…" : "Send"));
}

function MainPage(props) {
  const { st, refresh, go } = props;
  const on = st.enabled !== false;
  const running = st.running && st.running.length ? st.running.map((g) => g.name).join(", ") : "";
  return h("div", null,
    h(PanelSection, { title: "Rory" },
      h(Toggle, {
        label: on ? "Rory is on" : "Rory is off",
        description: on ? null : "The microphone is closed and every model is unloaded.",
        checked: on,
        onChange: async (value) => { await rpc.setConfig({ enabled: value }); refresh(); },
      })),
    on ? h(PanelSection, { title: "Now" },
      h(TaskLine, { st }),
      running ? h(Text, { dim: true }, `Game: ${running}`) : null,
      st.busy
        ? h(Button, { onClick: async () => { await rpc.cancel(); refresh(); } }, "Stop")
        : h(Button, { onClick: async () => { await rpc.listen(); refresh(); } }, st.listening ? "Stop listening" : "Talk now"),
      h(WaitingBox, { go }),
      h(CommandBox, { onSent: refresh })) : null,
    h(PanelSection, { title: "Yours" },
      h(Button, { onClick: () => go("notes") }, "Notes"),
      h(Button, { onClick: () => go("reminders") }, "Reminders and scenes")),
    h(PanelSection, { title: "More" },
      h(Button, { onClick: () => go("help") }, "What can Rory do?"),
      h(Button, { onClick: () => go("activity") }, "Activity"),
      h(Button, { onClick: () => go("teach") }, "Teach and memory"),
      h(Button, { onClick: () => go("settings") }, "Settings")));
}

// Pages that only lead to other pages: [page, name, what is there]
const MENUS = {
  activity: ["Activity", [
    ["tasks", "What Rory did", "Each request, its steps and their results."],
    ["requests", "What Rory heard", "Every command, with timings."],
    ["gaps", "What Rory couldn't do", "Requests it had no way to do yet."]]],
  teach: ["Teach and memory", [
    ["learn", "Teach by showing", "Record a task once, then run it by name."],
    ["memory", "What Rory remembers", "Preferences and fixes: switch off or forget."],
    ["setup", "About you", "Your names for things, apps and devices."]]],
  settings: ["Settings", [
    ["set_voice", "Voice", "Talk button, “Hey Rory”, spoken answers."],
    ["set_models", "Models", "Which local models Rory uses, and when they load."],
    ["set_cloud", "Cloud", "Optional: Claude, OpenAI, ChatGPT or your own server."],
    ["set_screen", "On screen", "Progress pill and this panel."],
    ["system", "This PC", "What Rory found on this PC."],
    ["set_debug", "Troubleshooting", "Keep recordings to see what went wrong."]]],
};
const PARENT = { task: "tasks", request: "requests", note: "notes" };
for (const menu of Object.keys(MENUS)) for (const [page] of MENUS[menu][1]) PARENT[page] = menu;

function MenuPage(props) {
  const [title, rows] = MENUS[props.name];
  return h("div", null,
    h(BackHeader, { title, onBack: props.back }),
    h(PanelSection, null, ...rows.map(([page, name, text]) =>
      h(Button, { key: page, description: text, onClick: () => props.go(page) }, name))));
}

// ------------------------------------------------------------------ requests log
const SOURCE_ICON = { voice: "🎙", wake: "🎙", button: "🎙", text: "⌨", api: "⌨", learned: "★" };

function RequestsPage(props) {
  const [items, setItems] = useState(null);
  const [total, setTotal] = useState(0);
  const [limit, setLimit] = useState(20);
  const load = async () => {
    const res = await rpc.requests(limit, 0);
    if (res && res.ok) { setItems(res.data.items); setTotal(res.data.total); }
    else setItems([]);
  };
  useEffect(() => {
    load();
    const timer = window.setInterval(load, 3000);
    return () => window.clearInterval(timer);
  }, [limit]);
  return h("div", null,
    h(BackHeader, { title: "What Rory heard", onBack: props.back }),
    h(PanelSection, { title: items ? `Latest ${items.length} of ${total}` : "Loading…" },
      items && !items.length ? h(Text, { dim: true }, "No requests yet.") : null,
      ...(items || []).map((item) => h(PanelSectionRow, { key: item.id },
        h(ButtonItem, {
          layout: "below",
          onClick: () => props.go("request", item.id),
          description: `${item.time.slice(11)} · ${item.skill || item.route || "?"} · ${seconds(item.total_s)}`,
        }, h("div", { style: { display: "flex", alignItems: "center", textAlign: "left", fontSize: "13px" } },
          h(Dot, { color: item.ok ? STAGE.done.color : STAGE.failed.color }),
          `${SOURCE_ICON[item.source] || "•"} ${item.text || "(nothing heard)"}`)))),
      items && items.length < total ? h(Button, { onClick: () => setLimit(limit + 20) }, "Show more") : null));
}

function Field(props) {
  if (props.value === undefined || props.value === null || props.value === "") return null;
  return h(Text, null, h("span", { style: { opacity: 0.6 } }, props.label + ": "), String(props.value));
}

function RequestPage(props) {
  const [req, setReq] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    (async () => {
      const res = await rpc.request(props.id);
      if (res && res.ok) setReq(res.data); else setError((res && res.error) || "Not found.");
    })();
  }, [props.id]);
  const back = h(BackHeader, { title: "Request", onBack: () => props.go("requests") });
  if (error) return h("div", null, back, h(PanelSection, null, h(Text, null, error)));
  if (!req) return h("div", null, back, h(PanelSection, null, h(Text, { dim: true }, "Loading…")));
  const intent = req.intent || {};
  const params = Object.keys(intent).filter((k) => k !== "action" && intent[k]).map((k) => `${k}=${intent[k]}`).join(", ");
  const thread = req.thread || [];
  return h("div", null, back,
    h(PanelSection, { title: req.time },
      h(Text, { style: { fontWeight: "bold" } }, `${SOURCE_ICON[req.source] || "•"} ${req.text || "(nothing heard)"}`),
      req.stt_raw && req.stt_raw !== req.text ? h(Field, { label: "Heard", value: req.stt_raw }) : null,
      h(Field, { label: "Speech", value: req.stt_s !== undefined ? `${seconds(req.stt_s)} (${req.stt_model || "whisper"})` : "" }),
      h(Field, { label: "Route", value: req.route ? `${req.route} → ${req.skill || "?"} (${seconds(req.route_s)})` : "" }),
      h(Field, { label: "Parameters", value: params }),
      h(Field, { label: "Ran on", value: req.gpu === undefined ? "" : (req.gpu ? "GPU" : "CPU") }),
      h(Field, { label: "Total", value: seconds(req.total_s) })),
    h(PanelSection, { title: "Thread" },
      ...thread.map((entry, index) => {
        const info = STAGE[entry.stage] || { label: entry.stage || "…", color: "#999" };
        const step = entry.steps ? ` ${entry.step}/${entry.steps}` : "";
        return h(PanelSectionRow, { key: index },
          h("div", { style: { display: "flex", fontSize: "12px", lineHeight: "16px" } },
            h("span", { style: { width: "52px", opacity: 0.6, flex: "0 0 auto" } }, seconds(entry.t)),
            h(Dot, { color: info.color }),
            h("span", { style: { wordBreak: "break-word" } },
              h("b", null, info.label + step), entry.detail ? " · " + entry.detail : "")));
      })),
    h(PanelSection, { title: req.ok ? "Result" : "Failed" },
      h(Text, null, req.result || "—"),
      req.text ? h(Button, { onClick: async () => { await rpc.say(req.text); props.go("main"); } }, "Run again") : null));
}

// ------------------------------------------------------------------ watch and learn
function LearnPage(props) {
  const { st, refresh } = props;
  const [list, setList] = useState(null);
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(null);
  const watch = st.watch || {};
  const loadList = async () => {
    const res = await rpc.learned();
    setList(res && res.ok ? res.data.learned : []);
  };
  useEffect(() => { loadList(); }, [watch.learned]);
  const act = async (fn, okText) => {
    setBusy(true);
    try {
      const res = await fn();
      if (!res || !res.ok) toast("Rory", (res && res.error) || "That did not work.");
      else if (okText) toast("Rory", okText);
    } finally { setBusy(false); refresh(); loadList(); }
  };
  const recording = watch.state === "recording";
  const ready = watch.state === "ready";
  return h("div", null,
    h(BackHeader, { title: "Teach by showing", onBack: props.back }),
    h(PanelSection, { title: "Teach a command" },
      h(Text, { dim: true }, recording
        ? `Recording… ${watch.shots || 0} screens, ${watch.events || 0} actions. Do the task, then End.`
        : ready ? "Recorded. Now say or type the command that should run it."
          : "Start, do the task with mouse, keyboard or controller, End, then name it."),
      h(Button, { disabled: busy || recording || ready, onClick: () => act(rpc.watchStart) }, "Start recording"),
      h(Button, { disabled: busy || !recording, onClick: () => act(rpc.watchEnd) }, "End recording"),
      ready || st.explaining ? h(Button, { disabled: busy, onClick: () => act(() => rpc.watchExplain("")) },
        st.explaining ? "Stop listening" : "Say the command") : null,
      ready ? h(NameBox, { onSave: (text) => act(() => rpc.watchExplain(text), "Saved.") }) : null),
    h(PanelSection, { title: list ? `Learned commands (${list.length})` : "Learned commands" },
      list && !list.length ? h(Text, { dim: true }, "None yet.") : null,
      ...(list || []).map((item) => h("div", { key: item.id }, h(Focusable, { style: { display: "flex", gap: "6px" } },
        h("div", { style: { flex: "1 1 auto" } },
          h(ButtonItem, { layout: "below", disabled: busy, onClick: () => act(() => rpc.learnedRun(item.id)),
            description: (item.steps || []).length ? `${item.steps.length} steps` : `${item.screens} screens` }, `▶ ${item.command}`)),
        (item.steps || []).length ? h("div", { style: { flex: "0 0 84px" } },
          h(ButtonItem, { layout: "below", onClick: () => setOpen(open === item.id ? null : item.id) }, open === item.id ? "Hide" : "Steps")) : null,
        h("div", { style: { flex: "0 0 64px" } },
          h(ButtonItem, { layout: "below", disabled: busy, onClick: () => act(() => rpc.learnedDelete(item.id)) }, "✕"))),
        open === item.id ? h(Text, { dim: true }, (item.steps || []).map((s, i) => h("div", { key: i }, `${i + 1}. ${s}`))) : null))),
    h(PanelSection, { title: "Storage" },
      h(Button, { disabled: busy, onClick: () => act(rpc.watchClear, "Cleared recordings.") }, "Delete all recordings")));
}

function NameBox(props) {
  const [text, setText] = useState("");
  return h("div", null,
    h(PanelSectionRow, null,
      h(TextField, { label: "Or type the command", value: text, onChange: (e) => setText(e && e.target ? e.target.value : "") })),
    h(Button, { disabled: !text.trim(), onClick: () => { props.onSave(text.trim()); setText(""); } }, "Save command"));
}

// ------------------------------------------------------------------ settings
const MODES = [
  { data: "auto", label: "Auto (GPU only when no game runs)" },
  { data: "cpu", label: "Always CPU" },
  { data: "gpu", label: "Always GPU" },
];
const KEEP = [
  { data: "0", label: "Unload right away" },
  { data: "1m", label: "1 minute" },
  { data: "3m", label: "3 minutes" },
  { data: "10m", label: "10 minutes" },
];

// ------------------------------------------------------------------ cloud agent
const CLOUD_PROVIDERS = [
  { data: "", label: "Local (Ollama)" },
  { data: "anthropic", label: "Claude (Anthropic API key)" },
  { data: "openai", label: "OpenAI (API key)" },
  { data: "codex", label: "ChatGPT plan (Codex CLI)" },
  { data: "compatible", label: "Other server (OpenAI format)" },
];
const CLOUD_EFFORTS = [
  { data: "low", label: "Low (fastest)" },
  { data: "medium", label: "Medium" },
  { data: "high", label: "High (slowest)" },
];

function CloudSection() {
  const [cs, setCs] = useState(null);
  const [key, setKey] = useState("");
  const [login, setLogin] = useState(null);
  const [address, setAddress] = useState(null);
  const [model, setModel] = useState(null);
  const [busy, setBusy] = useState(false);
  const load = async () => { const r = await rpc.cloudStatus(); if (r && r.ok) setCs(r.data); };
  useEffect(() => { load(); }, []);
  const run = async (fn) => {
    setBusy(true);
    try {
      const r = await fn();
      if (r && !r.ok) toast("Rory", r.error || "That didn't work.");
      else if (r && r.data && r.data.providers) setCs(r.data);
      return r;
    } finally { setBusy(false); }
  };
  if (!cs) return h(PanelSection, { title: "Main agent" }, h(Text, { dim: true }, "Loading…"));
  const p = cs.provider;
  const info = p ? cs.providers[p] : null;
  let state = "The agent runs on this PC.";
  if (p === "codex") {
    state = !info.installed ? "Codex CLI isn't installed. On the desktop run: npm i -g @openai/codex"
      : info.ready ? "Signed in with ChatGPT." : "Not signed in yet.";
  } else if (p === "compatible") {
    state = info.ready ? "Ready." : "Fill in the server's address and the model's name.";
  } else if (p) {
    state = info.ready ? `Key saved (${info.key})${info.from_env ? " from the environment" : ""}.` : "No API key yet.";
  }
  const children = [
    h(PanelSectionRow, { key: "p" }, h(DropdownItem, {
      label: "Main agent runs on",
      description: "Multi-step requests and screen reading. Quick commands stay local.",
      rgOptions: CLOUD_PROVIDERS, selectedOption: p,
      onChange: (opt) => { setLogin(null); setKey(""); run(() => rpc.cloudSet(opt.data, null, "", "", null)); },
    })),
    h(Text, { key: "s", dim: !(info && info.ready) }, state + (p && !cs.active ? " Using the local model until then." : "")),
  ];
  if (p === "anthropic" || p === "openai") {
    children.push(h(PanelSectionRow, { key: "k" }, h(TextField, {
      label: p === "anthropic" ? "Anthropic API key (console.anthropic.com)" : "OpenAI API key",
      value: key, bIsPassword: true, onChange: (e) => setKey(e && e.target ? e.target.value : ""),
    })));
    children.push(h(Button, { key: "ks", disabled: busy || !key.trim(),
      onClick: async () => { const r = await run(() => rpc.cloudSet(null, null, key.trim(), p, null)); if (r && r.ok) setKey(""); } },
      "Save key"));
    if (info.key && !info.from_env) children.push(h(Button, { key: "kc", disabled: busy,
      onClick: () => run(() => rpc.cloudLogout(p)) }, "Remove key"));
  }
  if (p === "compatible") {
    const url = address === null ? cs.base_url || "" : address;
    const name = model === null ? cs.model || "" : model;
    const text = (set) => (e) => set(e && e.target ? e.target.value : "");
    children.push(h(PanelSectionRow, { key: "ca" }, h(TextField, { label: "Address (for example https://openrouter.ai/api/v1)",
      value: url, onChange: text(setAddress) })));
    children.push(h(PanelSectionRow, { key: "cm" }, h(TextField, { label: "Model name", value: name, onChange: text(setModel) })));
    children.push(h(PanelSectionRow, { key: "ck" }, h(TextField, { label: "Key (leave empty if it needs none)",
      value: key, bIsPassword: true, onChange: text(setKey) })));
    children.push(h(Button, { key: "cs", disabled: busy || !url.trim() || !name.trim(), onClick: async () => {
      const r = await run(() => rpc.cloudSet(p, name.trim(), key.trim(), p, null, { base_url: url.trim() }));
      if (r && r.ok) { setKey(""); setAddress(null); setModel(null); }
    } }, "Save server"));
  }
  if (p === "codex" && info.installed) {
    if (!info.ready) children.push(h(Button, { key: "l", disabled: busy, onClick: async () => {
      const r = await run(() => rpc.cloudLogin());
      if (r && r.ok) setLogin(r.data);
    } }, "Sign in with ChatGPT"));
    if (login && !info.ready) {
      children.push(h(Text, { key: "lu" }, `On your phone or PC open ${login.url}` + (login.code ? ` and enter ${login.code}` : "")));
      children.push(h(Button, { key: "lr", disabled: busy, onClick: load }, "I've signed in"));
    }
    if (info.ready) children.push(h(Button, { key: "lo", disabled: busy, onClick: () => run(() => rpc.cloudLogout("codex")) }, "Sign out"));
  }
  if (p) {
    children.push(h(PanelSectionRow, { key: "e" }, h(DropdownItem, {
      label: "Thinking effort", description: `Model: ${cs.model || "provider default"}`,
      rgOptions: CLOUD_EFFORTS, selectedOption: cs.effort || "low",
      onChange: (opt) => run(() => rpc.cloudSet(p, null, "", "", opt.data)),
    })));
    children.push(h(Toggle, { key: "sc", label: "Send screenshots", checked: cs.send_screenshots,
      description: "Off: pictures of your screen stay on this PC and go to the local model.",
      onChange: (v) => run(() => rpc.cloudSet(null, null, "", "", null, { send_screenshots: v })) }));
    const month = cs.this_month || {};
    children.push(h(PanelSectionRow, { key: "li" }, h(DropdownItem, {
      label: "Spending limit per month",
      description: `This month: about $${Number(month.usd || 0).toFixed(2)}. At the limit, Rory goes back to the local model.`,
      rgOptions: [0, 1, 5, 10, 25, 50].concat([0, 1, 5, 10, 25, 50].includes(cs.monthly_limit_usd) ? [] : [cs.monthly_limit_usd])
        .map((v) => ({ data: v, label: v ? `$${v}` : "No limit" })), selectedOption: cs.monthly_limit_usd,
      onChange: (opt) => run(() => rpc.cloudSet(null, null, "", "", null, { monthly_limit_usd: opt.data })),
    })));
    children.push(h(PanelSectionRow, { key: "sk" }, h(DropdownItem, {
      label: "Use it for", description: "“Everything” works without Ollama.",
      rgOptions: [{ data: "agent", label: "Multi-step work" }, { data: "all", label: "Everything" }], selectedOption: cs.scope,
      onChange: (opt) => run(() => rpc.cloudSet(null, null, "", "", null, { scope: opt.data })),
    })));
    children.push(h(Text, { key: "n", dim: true },
      "What you ask is sent to the provider, and screenshots if you allow them. API keys are billed per use; a ChatGPT plan uses its own limits and is slower (a few seconds per step)."));
  }
  return h(PanelSection, { title: "Main agent" }, ...children);
}

function SettingsPage(props) {
  const { st, refresh } = props;
  const [learning, setLearning] = useState(false);
  const [models, setModels] = useState([]);
  useEffect(() => { rpc.models().then((r) => setModels((r && r.ok && r.data.installed) || [])); }, []);
  const modelOptions = (current) => (models.length ? models : [current]).filter(Boolean)
    .map((m) => ({ data: m, label: m }));
  const set = async (changes) => { await rpc.setConfig(changes); refresh(); };
  const ptt = st.ptt && st.ptt.codes && st.ptt.codes.length
    ? `${st.ptt.codes.length} button(s) on ${st.ptt.device || "any device"}. Press once and speak; press again to stop or cancel.`
    : "Not set yet.";
  const learn = async () => {
    setLearning(true);
    try {
      const res = await rpc.learnPtt();
      if (!res || !res.ok || !res.data.learned) toast("Rory", "No button was pressed.");
    } finally { setLearning(false); refresh(); }
  };
  const topics = {
    set_voice: () => ["Voice", [
    h(PanelSection, { title: "Talk button" },
      h(Text, { dim: true }, ptt),
      h(Button, { disabled: learning, onClick: learn }, learning ? "Press the button now…" : "Set talk button")),
    h(PanelSection, { title: "Listening and speaking" },
      h(Toggle, { label: "Listen for “Hey Rory”", checked: st.wake_word,
        description: "Small offline recognizer, ~150 MB RAM, ~2% of one core. Off: mic closed until you press the button.",
        onChange: (v) => set({ wake_word: v }) }),
      st.wake_error ? h(Text, null, st.wake_error) : null,
      h(Toggle, { label: "Sound cues", checked: st.sound_cues, description: "Chime when listening starts and stops.",
        onChange: (v) => set({ sound_cues: v }) }),
      h(Toggle, { label: "Spoken answers", checked: st.voiceover, description: "Read answers aloud. Made on this PC, without the graphics card.",
        onChange: (v) => set({ voiceover: v }) }),
      (st.voices || []).length ? h(PanelSectionRow, null, h(DropdownItem, {
        label: "Rory's voice", description: "Choosing one plays a short sample.",
        rgOptions: st.voices.map((v) => ({ data: v.id, label: v.name })),
        selectedOption: st.voice,
        onChange: async (opt) => { await set({ voice: opt.data }); rpc.voiceTry(opt.data); },
      })) : h(Text, { dim: true }, "No voice is installed, so Rory answers with text."),
      (st.voices || []).length ? h(Button, { onClick: () => rpc.voiceTry(st.voice) }, "Play a sample") : null,
      h(PanelSectionRow, null, h(DropdownItem, {
        label: "Speech model",
        rgOptions: [
          { data: "fast", label: "Fast (small.en, ~1 s, 300 MB)" },
          { data: "accurate", label: "Accurate (large-v3-turbo, ~3 s, 650 MB)" },
        ],
        selectedOption: st.stt_quality,
        onChange: (opt) => set({ stt_quality: opt.data }),
      })),
      h(PanelSectionRow, null, h(DropdownItem, {
        label: "Keep listening after a command", description: "Say the next command without “Hey Rory”. Talk that isn’t meant for Rory is ignored.",
        rgOptions: [
          { data: 0, label: "Off" },
          { data: 5, label: "5 seconds" },
          { data: 10, label: "10 seconds" },
          { data: 20, label: "20 seconds" },
          { data: 30, label: "30 seconds" },
        ],
        selectedOption: st.chat_s,
        onChange: (opt) => set({ chat_s: opt.data }),
      })),
      h(PanelSectionRow, null, h(DropdownItem, {
        label: "New conversation after", description: "Until then “it”, “there” or “the other one” can mean what you said before.",
        rgOptions: [
          { data: 30, label: "30 seconds of quiet" },
          { data: 60, label: "1 minute" },
          { data: 90, label: "1.5 minutes" },
          { data: 180, label: "3 minutes" },
          { data: 300, label: "5 minutes" },
          { data: 600, label: "10 minutes" },
        ],
        selectedOption: st.thread_idle_s,
        onChange: (opt) => set({ thread_idle_s: opt.data }),
      })))]],
    set_models: () => ["Models", [
    h(PanelSection, { title: "Which model does what" },
      h(PanelSectionRow, null, h(DropdownItem, {
        label: "Quick commands", description: "One-line commands. Small = fast.",
        rgOptions: modelOptions(st.llm_model), selectedOption: st.llm_model,
        onChange: (opt) => set({ llm_model: opt.data }),
      })),
      h(PanelSectionRow, null, h(DropdownItem, {
        label: "Agent / multi-step", description: "Plans multi-step requests, fixes misheard names, sees and drives the screen. Needs a model that can see images.",
        rgOptions: modelOptions(st.agent_model), selectedOption: st.agent_model,
        onChange: (opt) => set({ agent_model: opt.data }),
      })),
      h(Toggle, { label: "Bigger model on the desktop", checked: !!st.bigger_model,
        description: "Off: the agent model above does everything. On: a bigger, slower one takes over while no game runs and it fits in the video memory.",
        onChange: (v) => set({ bigger_model: v }) }),
      st.bigger_model && h(PanelSectionRow, null, h(DropdownItem, {
        label: "Which bigger model",
        rgOptions: modelOptions(st.agent_model_desktop), selectedOption: st.agent_model_desktop,
        onChange: (opt) => set({ agent_model_desktop: opt.data }),
      }))),
    h(PanelSection, { title: "When they run" },
      h(PanelSectionRow, null, h(DropdownItem, {
        label: "Language model runs on", rgOptions: MODES, selectedOption: st.inference,
        onChange: (opt) => set({ inference: opt.data }),
      })),
      h(PanelSectionRow, null, h(DropdownItem, {
        label: "Keep the language model loaded", rgOptions: KEEP, selectedOption: st.llm_keep_alive || "3m",
        onChange: (opt) => set({ llm_keep_alive: opt.data }),
      })),
      h(Toggle, { label: "Screen agent may use the GPU in games", checked: st.vision_gpu_in_game,
        description: "Only while the game sits in a menu. Much faster, briefly uses VRAM.",
        onChange: (v) => set({ vision_gpu_in_game: v }) }))]],
    set_cloud: () => ["Cloud", [h(CloudSection, null)]],
    set_screen: () => ["On screen", [
    h(PanelSection, { title: "Progress pill" },
      h(Toggle, { label: "Show it", checked: st.hud,
        description: "One live line over the game while Rory works. Off: a toast at the start and the end instead.",
        onChange: (v) => set({ hud: v }) }),
      h(PanelSectionRow, null, h(DropdownItem, {
        label: "Pill size",
        rgOptions: [
          { data: 0.8, label: "Small" },
          { data: 1.0, label: "TV (default)" },
          { data: 1.3, label: "Large" },
          { data: 1.6, label: "Extra large" },
        ],
        selectedOption: st.hud_scale || 1.0,
        onChange: (opt) => set({ hud_scale: opt.data }),
      }))),
    h(PanelSection, { title: "This panel" },
      h(PanelSectionRow, null, h(DropdownItem, {
        label: "Show in Steam without Decky", description: "In the Quick Access menu, opened with the View button.",
        rgOptions: [{ data: "auto", label: "When Decky doesn't show it" }, { data: "on", label: "Always" }, { data: "off", label: "Never" }],
        selectedOption: st.steam_panel || "auto",
        onChange: (opt) => set({ steam_panel: opt.data }),
      })))]],
    set_debug: () => ["Troubleshooting", [
    h(PanelSection, { title: "Recordings" },
      h(Toggle, { label: "Keep audio of requests", checked: st.debug,
        description: "Saves each recording next to its entry in Activity (newest 300).",
        onChange: (v) => set({ debug: v }) }))]],
  };
  const [title, sections] = topics[props.name]();
  return h("div", null, h(BackHeader, { title, onBack: props.back }), ...sections);
}

// ------------------------------------------------------------------ shell
let savedPage = { name: "main", arg: null };  // survives closing and reopening the panel

// ------------------------------------------------------------------ tasks (v3 engine)
const STEP_COLOR = { done: STAGE.done.color, failed: STAGE.failed.color, running: STAGE.acting.color,
  waiting_user: STAGE.transcribing.color, pending: "#777", skipped: "#555" };
const TASK_COLOR = { done: STAGE.done.color, failed: STAGE.failed.color, running: STAGE.acting.color,
  waiting_user: STAGE.transcribing.color, cancelled: "#777" };

function clock(ts) {
  if (!ts) return "";
  const d = new Date(ts * 1000);
  return d.toTimeString().slice(0, 5);
}

// A question Rory is waiting on: answer with the buttons, or say "yes" / "no".
function WaitingBox(props) {
  const [waiting, setWaiting] = useState(null);
  const [busy, setBusy] = useState(false);
  const load = async () => {
    const res = await rpc.tasks(1);
    setWaiting(res && res.ok ? res.data.waiting : null);
  };
  useEffect(() => {
    load();
    const timer = window.setInterval(load, 2000);
    return () => window.clearInterval(timer);
  }, []);
  if (!waiting) return null;
  const answer = async (yes) => { setBusy(true); await rpc.approve(waiting.task_id, yes); setBusy(false); load(); };
  return h("div", null,
    h(Text, { style: { color: STAGE.transcribing.color } }, "Waiting for you: " + waiting.question),
    waiting.kind === "approval" ? h(Focusable, { style: { display: "flex", gap: "8px" }, "flow-children": "horizontal" },
      h(ButtonItem, { layout: "below", disabled: busy, onClick: () => answer(true) }, "Yes"),
      h(ButtonItem, { layout: "below", disabled: busy, onClick: () => answer(false) }, "No"))
      : h(Text, { dim: true }, "Say or type your answer."),
    h(Button, { onClick: () => props.go("task", waiting.task_id) }, "Show the task"));
}

function TasksPage(props) {
  const [items, setItems] = useState(null);
  const load = async () => {
    const res = await rpc.tasks(30);
    setItems(res && res.ok ? res.data.tasks : []);
  };
  useEffect(() => {
    load();
    const timer = window.setInterval(load, 2000);
    return () => window.clearInterval(timer);
  }, []);
  return h("div", null,
    h(BackHeader, { title: "What Rory did", onBack: props.back }),
    h(PanelSection, { title: items ? `Latest ${items.length}` : "Loading…" },
      items && !items.length ? h(Text, { dim: true }, "No tasks yet. Multi-step and new requests show up here.") : null,
      ...(items || []).map((t) => h(PanelSectionRow, { key: t.id },
        h(ButtonItem, { layout: "below", onClick: () => props.go("task", t.id),
          description: `${clock(t.created)} · ${t.status} · ${t.domain || ""}` },
          h("div", { style: { display: "flex", alignItems: "center", textAlign: "left", fontSize: "13px" } },
            h(Dot, { color: TASK_COLOR[t.status] || "#777", glow: t.status === "running" }), t.request))))));
}

function TaskPage(props) {
  const [task, setTask] = useState(null);
  const [busy, setBusy] = useState(false);
  const load = async () => {
    const res = await rpc.task(props.id);
    if (res && res.ok) setTask(res.data);
  };
  useEffect(() => {
    load();
    const timer = window.setInterval(load, 1500);
    return () => window.clearInterval(timer);
  }, [props.id]);
  if (!task) return h("div", null, h(BackHeader, { title: "Task", onBack: () => props.go("tasks") }),
    h(PanelSection, null, h(Text, { dim: true }, "Loading…")));
  const tools = (task.events || []).filter((e) => e.kind === "tool");
  const answer = async (yes) => { setBusy(true); await rpc.approve(task.id, yes); setBusy(false); load(); };
  const waiting = task.pending_approval;
  return h("div", null,
    h(BackHeader, { title: "Task", onBack: () => props.go("tasks") }),
    h(PanelSection, { title: task.request },
      h(Text, null, h(Dot, { color: TASK_COLOR[task.status] || "#777" }), `${task.status} · ${clock(task.created)}` +
        (task.finished ? ` · ${Math.max(0, task.finished - task.created).toFixed(1)} s` : "")),
      task.result ? h(Text, null, task.result) : null,
      waiting && waiting.kind === "approval" ? h(Focusable, { style: { display: "flex", gap: "8px" }, "flow-children": "horizontal" },
        h(ButtonItem, { layout: "below", disabled: busy, onClick: () => answer(true) }, "Yes"),
        h(ButtonItem, { layout: "below", disabled: busy, onClick: () => answer(false) }, "No")) : null),
    h(PanelSection, { title: "Plan" },
      ...(task.steps || []).map((s) => h(Text, { key: s.id },
        h(Dot, { color: STEP_COLOR[s.status] || "#777", glow: s.status === "running" }),
        h("b", null, `${s.idx + 1}. ${s.goal}`),
        s.note ? h("div", { style: { opacity: 0.7, marginLeft: "18px" } }, s.note) : null))),
    tools.length ? h(PanelSection, { title: "What it did" },
      ...tools.slice(-12).map((e) => {
        const r = (e.data && e.data.result) || {};
        const change = r.before !== undefined || r.after !== undefined
          ? ` · ${JSON.stringify(r.before)} → ${JSON.stringify(r.after)}` : "";
        const mark = r.verified === true ? " ✓" : r.verified === false ? " ✗" : "";
        return h(Text, { key: e.id, dim: true },
          h(Dot, { color: r.ok ? STAGE.done.color : STAGE.failed.color }),
          `${e.data.tool}${change}${mark}` + (r.reason || r.error ? ` · ${r.reason || r.error}` : ""));
      })) : null);
}

// ------------------------------------------------------------------ memory
const MEMORY_KINDS = [["preference", "Preferences"], ["procedure", "Procedures"], ["episode", "Past fixes"]];

function memoryText(kind, m) {
  if (kind === "preference") return `${m.scope ? m.scope + ": " : ""}${m.key} = ${m.value}`;
  if (kind === "procedure") return `${m.name}${m.scope ? " (" + m.scope + ")" : ""}`;
  return `${m.symptom || ""}${m.fix ? " → " + m.fix : ""}`;
}

function MemoryPage(props) {
  const [data, setData] = useState(null);
  const load = async () => {
    const res = await rpc.memory();
    setData(res && res.ok ? res.data : {});
  };
  useEffect(() => { load(); }, []);
  const change = async (kind, id, action, enabled) => { await rpc.memoryChange(kind, id, action, enabled); load(); };
  return h("div", null,
    h(BackHeader, { title: "What Rory remembers", onBack: props.back }),
    data === null ? h(PanelSection, null, h(Text, { dim: true }, "Loading…")) : null,
    ...(data ? MEMORY_KINDS.map(([kind, title]) => {
      const rows = data[kind] || [];
      return h(PanelSection, { key: kind, title: `${title} (${rows.length})` },
        rows.length ? null : h(Text, { dim: true }, kind === "preference"
          ? "Say “remember that …” or “from now on …” to teach Rory." : "Nothing yet."),
        ...rows.map((m) => h("div", { key: m.id },
          h(Toggle, { label: memoryText(kind, m), description: m.enabled === 0 ? "Off: not used" : null,
            checked: m.enabled !== 0, onChange: (v) => change(kind, m.id, "enable", v) }),
          h(Button, { onClick: () => change(kind, m.id, "delete") }, "Forget"))));
    }) : []));
}

// ------------------------------------------------------------------ notes
const LINE_BREAK = " / ";  // TextField is one line: new lines are shown as " / " while editing

function NotesPage(props) {
  const [data, setData] = useState(null);
  const load = async () => {
    const res = await rpc.notes();
    setData(res && res.ok ? res.data : { notes: [], shown: null });
  };
  useEffect(() => { load(); }, []);
  const notes = (data && data.notes) || [];
  return h("div", null,
    h(BackHeader, { title: "Notes", onBack: props.back }),
    h(PanelSection, null,
      h(Button, { onClick: () => props.go("note", 0) }, "New note"),
      data && data.shown ? h(Button, { onClick: async () => { await rpc.noteHide(); load(); } }, "Hide the note on screen") : null,
      h(Text, { dim: true }, "Or say “take a note: …”, “show my Deadlock note”, “hide note”.")),
    data === null ? h(PanelSection, null, h(Text, { dim: true }, "Loading…")) : null,
    data && !notes.length ? h(PanelSection, null, h(Text, { dim: true }, "No notes yet.")) : null,
    notes.length ? h(PanelSection, { title: `Your notes (${notes.length})` },
      ...notes.map((n) => h(PanelSectionRow, { key: n.id },
        h(ButtonItem, { layout: "below", onClick: () => props.go("note", n.id),
          description: (n.scope && n.scope !== "global" ? n.scope + " · " : "") + (n.body || "").split("\n")[0].slice(0, 80) },
          (data.shown === n.id ? "● " : "") + n.title)))) : null);
}

function NotePage(props) {
  const isNew = !props.id;
  const [note, setNote] = useState(isNew ? { title: "", body: "", scope: "global" } : null);
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    if (isNew) return;
    (async () => {
      const res = await rpc.notes();
      const found = res && res.ok ? (res.data.notes || []).find((n) => n.id === props.id) : null;
      setNote(found ? { ...found, body: (found.body || "").split("\n").join(LINE_BREAK) } : { missing: true });
    })();
  }, [props.id]);
  if (!note) return h("div", null, h(BackHeader, { title: "Note", onBack: () => props.go("notes") }),
    h(PanelSection, null, h(Text, { dim: true }, "Loading…")));
  if (note.missing) return h("div", null, h(BackHeader, { title: "Note", onBack: () => props.go("notes") }),
    h(PanelSection, null, h(Text, { dim: true }, "This note is gone.")));
  const field = (key, label) => h(PanelSectionRow, null, h(TextField, {
    label, value: note[key] || "",
    onChange: (e) => setNote({ ...note, [key]: e && e.target ? e.target.value : String(e || "") }) }));
  const save = async () => {
    setSaving(true);
    try {
      const body = (note.body || "").split(LINE_BREAK.trim()).map((x) => x.trim()).join("\n");
      const res = await rpc.noteSave(note.id || 0, note.title || "", body, note.scope || "global");
      if (res && res.ok) props.go("note", res.data.id);
      else toast("Rory", (res && res.error) || "Could not save the note.");
    } finally { setSaving(false); }
  };
  return h("div", null,
    h(BackHeader, { title: isNew ? "New note" : note.title, onBack: () => props.go("notes") }),
    h(PanelSection, null,
      field("title", "Title"),
      field("body", "Text (use / for a new line)"),
      field("scope", "Game (or global)"),
      h(Button, { disabled: saving || !(note.body || "").trim(), onClick: save }, saving ? "Saving…" : "Save"),
      isNew ? null : h(Button, { onClick: async () => { await rpc.noteShow(note.id); toast("Rory", "Note on screen. Say “hide note” to close it."); } }, "Show on screen"),
      isNew ? null : h(Button, { onClick: async () => { await rpc.noteHide(); } }, "Hide from screen"),
      isNew ? null : h(Button, { onClick: async () => { await rpc.noteDelete(note.id); props.go("notes"); } }, "Delete")),
    isNew ? null : h(PanelSection, { title: "Preview" },
      ...(note.body || "").split(LINE_BREAK.trim()).map((line, i) => h(Text, { key: i }, line.trim() || " "))));
}

// ------------------------------------------------------------------ what can Rory do
function HelpPage(props) {
  const [data, setData] = useState(null);
  useEffect(() => { (async () => {
    const res = await rpc.help("");
    setData(res && res.ok ? res.data : { sections: [] });
  })(); }, []);
  return h("div", null,
    h(BackHeader, { title: "What can Rory do?", onBack: props.back }),
    data === null ? h(PanelSection, null, h(Text, { dim: true }, "Loading…")) : null,
    ...(data ? data.sections.map((sec) => h(PanelSection, { key: sec.title, title: sec.title },
      ...sec.items.map((item, i) => h("div", { key: i },
        h(Text, null, item.what),
        h(Text, { dim: true }, "Say: “" + item.say + "”"))))) : []),
    h(PanelSection, null, h(Text, { dim: true }, "You can also ask “what can you do with Deadlock?” or “what can you do in Steam?”.")));
}

// ------------------------------------------------------------------ set up / what Rory knows
function SetupPage(props) {
  const [qs, setQs] = useState(null);
  const [vals, setVals] = useState({});
  const [knows, setKnows] = useState(null);
  const [busy, setBusy] = useState(false);
  const load = async () => {
    const q = await rpc.setupQuestions();
    if (q && q.ok) { setQs(q.data.questions); setVals(q.data.answers || {}); }
    const k = await rpc.knows();
    setKnows(k && k.ok ? k.data : null);
  };
  useEffect(() => { load(); }, []);
  const scan = async () => { setBusy(true); await rpc.setupScan(); setBusy(false); load(); };
  const save = async (key) => { await rpc.setupAnswer(key, vals[key] || ""); load(); };
  const facts = (knows && knows.facts) || {};
  const shown = ["cpu", "ram_gb", "gpus", "os_flavor", "session", "displays_connected", "audio_outputs",
    "bluetooth_paired", "controllers", "default_browser", "messengers", "mail_calendar_apps", "installed_appids"];
  const show = (v) => { try { const x = JSON.parse(v); if (Array.isArray(x)) return x.map((g) => g && g.name ? g.name : g).join(", ").slice(0, 160); return String(x).slice(0, 160); } catch (e) { return String(v).slice(0, 160); } };
  return h("div", null,
    h(BackHeader, { title: "About you", onBack: props.back }),
    h(PanelSection, { title: "Scan this PC" },
      h(Text, { dim: true }, "Reads only: hardware, screens, sound, Bluetooth, controllers, apps, Steam games. Or say “set yourself up”."),
      h(Button, { onClick: scan, disabled: busy }, busy ? "Scanning…" : (facts.initialized ? "Scan again" : "Scan now"))),
    h(PanelSection, { title: "About you" },
      ...(qs || []).map((q) => h("div", { key: q.key },
        h(TextField, { label: q.ask, value: vals[q.key] || "",
          onChange: (e) => setVals({ ...vals, [q.key]: e && e.target ? e.target.value : "" }) }),
        h(Button, { onClick: () => save(q.key) }, "Save")))),
    h(PanelSection, { title: "What Rory knows" },
      ...shown.filter((k) => facts[k] !== undefined).map((k) => h("div", { key: k },
        h(Text, null, k.replace(/_/g, " ")), h(Text, { dim: true }, show(facts[k])))),
      ...((knows && knows.preferences) || []).map((p) => h("div", { key: "p" + p.id },
        h(Text, null, `${p.scope}: ${p.key}`), h(Text, { dim: true }, String(p.value).slice(0, 160)))),
      h(Button, { onClick: () => props.go("memory") }, "Edit or forget")));
}

function RemindersPage(props) {
  const [rows, setRows] = useState(null);
  const [saved, setSaved] = useState({ timer: "", profiles: [], scenes: [] });
  const load = async () => {
    const r = await rpc.reminders(); setRows(r && r.ok ? r.data.reminders : []);
    const s = await rpc.saved(); if (s && s.ok) setSaved(s.data);
  };
  useEffect(() => { load(); }, []);
  const item = (kind, key, title, text, label) => h("div", { key: kind + key },
    h(Text, null, title), text ? h(Text, { dim: true }, text) : null,
    h(Button, { onClick: async () => { await rpc.savedDelete(kind, key); load(); } }, label));
  return h("div", null,
    h(BackHeader, { title: "Reminders and scenes", onBack: props.back }),
    saved.timer ? h(PanelSection, { title: "Sleep timer" }, item("timer", "", saved.timer, "", "Cancel")) : null,
    h(PanelSection, { title: "Scenes" },
      saved.scenes.length ? null : h(Text, { dim: true }, "None. Change some settings, then say “save this as movie night”."),
      ...saved.scenes.map((s) => item("scene", s.name, s.name, s.text, "Delete"))),
    h(PanelSection, { title: "Settings per game" },
      saved.profiles.length ? null : h(Text, { dim: true }, "None. Say “always run Hades with HDR on”."),
      ...saved.profiles.map((p) => item("profile", p.appid, p.game, p.text, "Delete"))),
    h(PanelSection, { title: "Reminders" },
      rows === null ? h(Text, { dim: true }, "Loading…") : null,
      rows && !rows.length ? h(Text, { dim: true }, "None. Say “remind me in 20 minutes to …”.") : null,
      ...(rows || []).map((r) => h("div", { key: r.id },
        h(Text, null, r.text), h(Text, { dim: true }, r.when),
        h(Button, { onClick: async () => { await rpc.reminderCancel(r.text); load(); } }, "Cancel")))));
}

function GapsPage(props) {
  const [rows, setRows] = useState(null);
  useEffect(() => { (async () => { const r = await rpc.gaps(); setRows(r && r.ok ? r.data.gaps : []); })(); }, []);
  return h("div", null,
    h(BackHeader, { title: "What Rory couldn't do", onBack: props.back }),
    h(PanelSection, null,
      h(Text, { dim: true }, "Requests Rory had no way to do yet, and what it tried. Teach one with “show me once”."),
      rows && !rows.length ? h(Text, { dim: true }, "Nothing yet.") : null,
      ...(rows || []).map((g) => h("div", { key: g.id },
        h(Text, null, g.request),
        h(Text, { dim: true }, `${clock(g.created)} · ${g.outcome} · tried ${(g.tried || []).join(", ") || "nothing"}`)))));
}

// ------------------------------------------------------------------ my system (discovery)
function SystemPage(props) {
  const [info, setInfo] = useState(null);
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const load = async () => {
    const res = await rpc.discovery();
    setInfo(res && res.ok ? res.data : null);
  };
  useEffect(() => { load(); }, []);
  const run = async () => {
    setBusy(true);
    const res = await rpc.initialize();
    setResult(res && res.ok ? res.data : { error: (res && res.error) || "No answer." });
    setBusy(false);
    load();
  };
  const caps = (info && info.capabilities) || {};
  return h("div", null,
    h(BackHeader, { title: "This PC", onBack: props.back }),
    h(PanelSection, { title: "What Rory knows" },
      h(Text, { dim: true }, info && info.initialized
        ? `Scanned at ${clock(info.initialized)}. ${caps.supported || 0} supported, ${caps.available || 0} available, ` +
          `${caps.limited || 0} limited, ${caps.requires_permission || 0} ask first, ${caps.unsupported || 0} unsupported.`
        : "Not scanned yet. The scan only reads: hardware, audio, controllers, Steam libraries and games."),
      h(Button, { disabled: busy, onClick: run }, busy ? "Scanning…" : (info && info.initialized ? "Scan again" : "Initialize my system"))),
    result ? h(PanelSection, { title: "Found" },
      result.error ? h(Text, null, result.error) : [
        h(Field, { key: "d", label: "System", value: `${result.distro} · kernel ${result.kernel}` }),
        h(Field, { key: "g", label: "GPU", value: result.gpu }),
        h(Field, { key: "a", label: "Audio", value: result.audio }),
        h(Field, { key: "c", label: "Controllers", value: (result.controllers || []).join(", ") || "none seen" }),
        h(Field, { key: "s", label: "Session", value: result.session }),
        h(Field, { key: "n", label: "Games", value: result.games }),
        h(Field, { key: "t", label: "Took", value: `${result.seconds} s` })]) : null);
}

function Content() {
  const [st, setSt] = useState(null);
  const [error, setError] = useState(null);
  const [page, setPage] = useState(savedPage);
  const go = (name, arg) => { savedPage = { name, arg: arg === undefined ? null : arg }; setPage(savedPage); };

  const refresh = async () => {
    try {
      const res = await rpc.status();
      if (res && res.ok) { setSt(res.data); setError(null); hudVisible = !!res.data.hud_visible; }
      else setError((res && res.error) || "No answer.");
    } catch (err) { setError(String(err)); }
  };
  useEffect(() => {
    refresh();
    const timer = window.setInterval(refresh, 1000);
    return () => window.clearInterval(timer);
  }, []);

  if (error) {
    return h("div", null,
      h(SetupPanel, { reason: error, onDone: refresh }),
      h(PanelSection, { title: "Already set up?" },
        h(Text, { dim: true }, "Start the service with: systemctl --user start voice-pilot"),
        h(Button, { onClick: refresh }, "Retry")));
  }
  if (!st) return h(PanelSection, { title: "Rory" }, h(Text, { dim: true }, "Loading…"));

  const props = { st, refresh, go, name: page.name, back: () => go(PARENT[page.name] || "main") };
  if (MENUS[page.name]) return h(MenuPage, props);
  if (page.name.startsWith("set_")) return h(SettingsPage, props);
  if (page.name === "tasks") return h(TasksPage, props);
  if (page.name === "task") return h(TaskPage, { ...props, id: page.arg });
  if (page.name === "memory") return h(MemoryPage, props);
  if (page.name === "notes") return h(NotesPage, props);
  if (page.name === "note") return h(NotePage, { ...props, id: page.arg });
  if (page.name === "help") return h(HelpPage, props);
  if (page.name === "setup") return h(SetupPage, props);
  if (page.name === "reminders") return h(RemindersPage, props);
  if (page.name === "gaps") return h(GapsPage, props);
  if (page.name === "system") return h(SystemPage, props);
  if (page.name === "requests") return h(RequestsPage, props);
  if (page.name === "request") return h(RequestPage, { ...props, id: page.arg });
  if (page.name === "learn") return h(LearnPage, props);
  return h(MainPage, props);
}

let plugin;
try {
  eventLoop();
  plugin = definePlugin(() => ({
    name: "Rory",
    titleView: h("div", { className: titleClass }, "Rory"),
    content: h(Boundary, null, h(Content)),
    icon: h(Icon),
    onDismount() { stopLoop = true; },
  }));
} catch (error) {
  console.error("Rory failed to start", error);
  plugin = definePlugin(() => ({
    name: "Rory",
    content: h("div", null, "Rory failed to start. Decky is still running."),
    icon: h(Icon),
    onDismount() {},
  }));
}

export default plugin;
