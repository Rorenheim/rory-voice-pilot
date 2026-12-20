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
      h(CommandBox, { onSent: refresh })) : null,
    h(PanelSection, { title: "More" },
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
        onChange: (v) => set({ hud: v }) })),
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
