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
  notes: callable("notes"),
  noteSave: callable("note_save"),
  noteDelete: callable("note_delete"),
  noteShow: callable("note_show"),
  noteHide: callable("note_hide"),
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
const SETUP_NOTE = "Downloads up to ~11 GB once: speech models (250 MB), Ollama (1.7 GB, skipped if you already have it), qwen3:4b (2.5 GB) and qwen3-vl:8b (6.2 GB). Runs in the background; you can close this panel.";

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
        label: "Rory is on",
        description: on ? null : "Off: microphone closed, every model unloaded.",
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
    h(PanelSection, { title: "More" },
      h(Button, { onClick: () => go("notes") }, "Notes"),
      h(Button, { onClick: () => go("help") }, "What can Rory do?"),
      h(Button, { onClick: () => go("tasks") }, "Tasks"),
      h(Button, { onClick: () => go("memory") }, "Memory"),
      h(Button, { onClick: () => go("system") }, "My system"),
      h(Button, { onClick: () => go("requests") }, "Requests"),
      h(Button, { onClick: () => go("learn") }, "Watch and learn"),
      h(Button, { onClick: () => go("settings") }, "Settings")));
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
    h(BackHeader, { title: "Requests", onBack: () => props.go("main") }),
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
    h(BackHeader, { title: "Watch and learn", onBack: () => props.go("main") }),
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
      ...(list || []).map((item) => h(Focusable, { key: item.id, style: { display: "flex", gap: "6px" } },
        h("div", { style: { flex: "1 1 auto" } },
          h(ButtonItem, { layout: "below", disabled: busy, onClick: () => act(() => rpc.learnedRun(item.id)),
            description: `${item.screens} screens` }, `▶ ${item.command}`)),
        h("div", { style: { flex: "0 0 64px" } },
          h(ButtonItem, { layout: "below", disabled: busy, onClick: () => act(() => rpc.learnedDelete(item.id)) }, "✕"))))),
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

function SettingsPage(props) {
  const { st, refresh } = props;
  const [learning, setLearning] = useState(false);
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
  return h("div", null,
    h(BackHeader, { title: "Settings", onBack: () => props.go("main") }),
    h(PanelSection, { title: "Talk button" },
      h(Text, { dim: true }, ptt),
      h(Button, { disabled: learning, onClick: learn }, learning ? "Press the button now…" : "Set talk button")),
    h(PanelSection, { title: "Voice" },
      h(Toggle, { label: "Listen for “Hey Rory”", checked: st.wake_word,
        description: "Small offline recognizer, ~150 MB RAM, ~2% of one core. Off: mic closed until you press the button.",
        onChange: (v) => set({ wake_word: v }) }),
      st.wake_error ? h(Text, null, st.wake_error) : null,
      h(Toggle, { label: "Sound cues", checked: st.sound_cues, description: "Chime when listening starts and stops.",
        onChange: (v) => set({ sound_cues: v }) }),
      h(Toggle, { label: "Spoken answers", checked: st.voiceover, description: "Read answers aloud with the local Piper voice.",
        onChange: (v) => set({ voiceover: v }) }),
      h(PanelSectionRow, null, h(DropdownItem, {
        label: "Speech model",
        rgOptions: [
          { data: "fast", label: "Fast (small.en, ~1 s, 300 MB)" },
          { data: "accurate", label: "Accurate (large-v3-turbo, ~3 s, 650 MB)" },
        ],
        selectedOption: st.stt_quality,
        onChange: (opt) => set({ stt_quality: opt.data }),
      }))),
    h(PanelSection, { title: "Progress" },
      h(Toggle, { label: "Progress pill", checked: st.hud,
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
    h(PanelSection, { title: "Performance" },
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
        onChange: (v) => set({ vision_gpu_in_game: v }) })),
    h(PanelSection, { title: "Diagnostics" },
      h(Toggle, { label: "Keep audio of requests", checked: st.debug,
        description: "Saves each recording next to its entry in Requests (newest 300).",
        onChange: (v) => set({ debug: v }) })));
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
    h(BackHeader, { title: "Tasks", onBack: () => props.go("main") }),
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
    h(BackHeader, { title: "Memory", onBack: () => props.go("main") }),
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
    h(BackHeader, { title: "Notes", onBack: () => props.go("main") }),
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
    h(BackHeader, { title: "What can Rory do?", onBack: () => props.go("main") }),
    data === null ? h(PanelSection, null, h(Text, { dim: true }, "Loading…")) : null,
    ...(data ? data.sections.map((sec) => h(PanelSection, { key: sec.title, title: sec.title },
      ...sec.items.map((item, i) => h("div", { key: i },
        h(Text, null, item.what),
        h(Text, { dim: true }, "Say: “" + item.say + "”"))))) : []),
    h(PanelSection, null, h(Text, { dim: true }, "You can also ask “what can you do with Deadlock?” or “what can you do in Steam?”.")));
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
    h(BackHeader, { title: "My system", onBack: () => props.go("main") }),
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

  const props = { st, refresh, go };
  if (page.name === "tasks") return h(TasksPage, props);
  if (page.name === "task") return h(TaskPage, { ...props, id: page.arg });
  if (page.name === "memory") return h(MemoryPage, props);
  if (page.name === "notes") return h(NotesPage, props);
  if (page.name === "note") return h(NotePage, { ...props, id: page.arg });
  if (page.name === "help") return h(HelpPage, props);
  if (page.name === "system") return h(SystemPage, props);
  if (page.name === "requests") return h(RequestsPage, props);
  if (page.name === "request") return h(RequestPage, { ...props, id: page.arg });
  if (page.name === "learn") return h(LearnPage, props);
  if (page.name === "settings") return h(SettingsPage, props);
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
