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
const { ButtonItem, DropdownItem, PanelSection, PanelSectionRow, ToggleField, staticClasses } = window.DFL;
const { Component, createElement, useEffect, useState } = window.SP_REACT;

const getStatus = callable("status");
const nextEvents = callable("next_events");
const setConfig = callable("set_config");
const learnPtt = callable("learn_ptt");
const cancelJob = callable("cancel");
const listenNow = callable("listen");
const watchStart = callable("watch_start");
const watchEnd = callable("watch_end");
const watchExplain = callable("watch_explain");
const watchClear = callable("watch_clear");
const setupStatus = callable("setup_status");
const setupStart = callable("setup_start");
const titleClass = staticClasses && staticClasses.Title ? staticClasses.Title : "";

// Background toast loop: runs while the plugin is loaded, not only while the panel is open.
let looping = false;
let stopLoop = false;
let lastId = -1;
const TOAST_KINDS = { heard: "Heard", working: "Rory", done: "Done", error: "Rory", info: "Rory" };

function toast(title, body, duration) {
  try {
    if (toaster && toaster.toast) toaster.toast({ title, body, duration: duration || 3500 });
  } catch (error) {
    console.error("Rory toast", error);
  }
}

async function eventLoop() {
  if (looping) return;
  looping = true;
  stopLoop = false;
  while (!stopLoop) {
    try {
      if (lastId < 0) {
        const st = await getStatus();
        lastId = st && st.ok ? st.data.last_id : -1;
        if (lastId < 0) { await sleep(10000); continue; }
      }
      const res = await nextEvents(lastId);
      if (!res || !res.ok) { lastId = -1; await sleep(10000); continue; }
      for (const ev of res.data.events) {
        lastId = Math.max(lastId, ev.id);
        if (ev.kind === "listening") toast("🎙 Listening…", "Speak now. It stops by itself when you go quiet.", 6000);
        else if (ev.kind === "working") toast("Rory", ev.message, 2500);
        else if (ev.kind === "step") toast("Rory · step", ev.message, 2500);
        else if (TOAST_KINDS[ev.kind]) toast(TOAST_KINDS[ev.kind], ev.message);
      }
    } catch (error) {
      console.error("Rory events", error);
      await sleep(5000);
    }
  }
  looping = false;
}

function sleep(ms) { return new Promise((resolve) => window.setTimeout(resolve, ms)); }

class Boundary extends Component {
  constructor(props) { super(props); this.state = { error: null }; }
  static getDerivedStateFromError(error) { return { error: error instanceof Error ? error.message : String(error) }; }
  render() {
    if (this.state.error) {
      return createElement(PanelSection, { title: "Rory" },
        createElement(PanelSectionRow, null, createElement("div", null, "The panel failed: " + this.state.error)));
    }
    return this.props.children;
  }
}

function Icon() {
  return createElement("svg", { viewBox: "0 0 24 24", width: "1em", height: "1em", fill: "currentColor" },
    createElement("path", { d: "M12 14a3 3 0 0 0 3-3V5a3 3 0 0 0-6 0v6a3 3 0 0 0 3 3zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V21h2v-3.08A7 7 0 0 0 19 11h-2z" }));
}

function Text(props) {
  return createElement(PanelSectionRow, null,
    createElement("div", { style: { fontSize: "12px", lineHeight: "16px", opacity: props.dim ? 0.7 : 1, wordBreak: "break-word" } }, props.children));
}


// First-run setup: downloads the speech models, Ollama (if missing) and the two
// language models, then installs and starts the voice-pilot user service.
const SETUP_NOTE = "Downloads up to ~11 GB once: speech models (250 MB), Ollama (1.7 GB, skipped if you already have it), qwen3:4b (2.5 GB) and qwen3-vl:8b (6.2 GB). Runs in the background; you can close this panel.";

function SetupPanel(props) {
  const [setup, setSetup] = useState(null);
  const [busy, setBusy] = useState(false);
  const poll = async () => {
    try {
      const res = await setupStatus();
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
    try { await setupStart(); await poll(); } finally { setBusy(false); }
  };
  const running = setup && setup.running;
  const steps = setup && setup.steps ? setup.steps.length : 0;
  const pct = setup && typeof setup.progress === "number" ? Math.round(setup.progress * 100) : 0;
  return createElement(PanelSection, { title: "Setup" },
    createElement(Text, null, props.reason || "Rory is not set up on this PC yet."),
    createElement(Text, { dim: true }, SETUP_NOTE),
    running ? createElement(Text, null, `Step ${(setup.step || 0) + 1} of ${steps}: ${setup.label} (${pct}%)`) : null,
    running && setup.detail ? createElement(Text, { dim: true }, setup.detail) : null,
    running ? createElement(PanelSectionRow, null, createElement("div", { style: { height: "6px", background: "#ffffff22", borderRadius: "3px" } },
      createElement("div", { style: { height: "6px", width: `${pct}%`, background: "#1a9fff", borderRadius: "3px" } }))) : null,
    setup && setup.error ? createElement(Text, null, "⚠ " + setup.error) : null,
    setup && setup.done ? createElement(Text, null, "Setup finished. Starting the service…") : null,
    running ? null : createElement(PanelSectionRow, null,
      createElement(ButtonItem, { layout: "below", disabled: busy, onClick: start },
        setup && setup.started ? "Continue setup" : "Set up Rory")));
}

const MODES = [
  { data: "auto", label: "Auto (GPU only when no game runs)" },
  { data: "cpu", label: "Always CPU" },
  { data: "gpu", label: "Always GPU" },
];

function Content() {
  const [st, setSt] = useState(null);
  const [error, setError] = useState(null);
  const [learning, setLearning] = useState(false);
  const [watchOpen, setWatchOpen] = useState(false);
  const [watchBusy, setWatchBusy] = useState(false);

  const refresh = async () => {
    try {
      const res = await getStatus();
      if (res && res.ok) { setSt(res.data); setError(null); } else { setError((res && res.error) || "No answer."); }
    } catch (err) { setError(String(err)); }
  };

  useEffect(() => {
    refresh();
    const timer = window.setInterval(refresh, 1500);
    return () => window.clearInterval(timer);
  }, []);

  if (error) {
    return createElement("div", null,
      createElement(SetupPanel, { reason: error, onDone: refresh }),
      createElement(PanelSection, { title: "Already set up?" },
        createElement(Text, { dim: true }, "Start the service with: systemctl --user start voice-pilot"),
        createElement(PanelSectionRow, null, createElement(ButtonItem, { layout: "below", onClick: refresh }, "Retry"))));
  }
  if (!st) return createElement(PanelSection, { title: "Rory" }, createElement(Text, { dim: true }, "Loading…"));

  const ptt = st.ptt && st.ptt.codes && st.ptt.codes.length
    ? `Talk button: ${st.ptt.codes.length} button(s) on ${st.ptt.device || "any device"}. Press once, speak; press again to stop early or cancel.`
    : "Push-to-talk is not set yet.";
  const running = st.running && st.running.length ? st.running.map((g) => g.name).join(", ") : "none";

  const learn = async () => {
    setLearning(true);
    toast("Rory", "Press and release the button (or combo) to use as the talk button…");
    try {
      const res = await learnPtt();
      if (!res || !res.ok || !res.data.learned) toast("Rory", "No button was pressed.");
    } finally { setLearning(false); refresh(); }
  };

  return createElement("div", null,
    createElement(PanelSection, { title: "Rory" },
      createElement(PanelSectionRow, null,
        createElement(ToggleField, {
          label: "Rory is on",
          description: "Off stops the microphone, wake word, and unloads every model so Game Mode gets the RAM and VRAM back.",
          checked: st.enabled !== false,
          onChange: async (value) => { await setConfig({ enabled: value }); refresh(); },
        }))),
    st.enabled === false ? createElement(PanelSection, { title: "Status" },
      createElement(Text, null, "Rory is off. Turn it back on when you want voice control."),
      createElement(PanelSectionRow, null,
        createElement(ButtonItem, { layout: "below", disabled: watchBusy,
          onClick: async () => {
            setWatchBusy(true);
            try {
              const res = await watchClear();
              toast("Rory", (res && res.ok) ? "Cleared recorded commands and screenshots." : ((res && res.error) || "Could not clear recordings."));
            } finally { setWatchBusy(false); refresh(); }
          } }, "Clear recorded commands and screenshots"))) : null,
    st.enabled === false ? null : createElement(PanelSection, { title: "Status" },
      st.listening
        ? createElement(PanelSectionRow, null, createElement("div", { style: { display: "flex", alignItems: "center", gap: "8px", fontWeight: "bold", color: "#ff5555" } },
            createElement("span", { style: { width: "12px", height: "12px", borderRadius: "6px", background: "#ff3b3b", boxShadow: "0 0 8px #ff3b3b" } }),
            "Listening…"))
        : null,
      createElement(Text, null, `State: ${st.state}${st.busy ? " (busy)" : ""} · ${st.gpu_now ? "GPU" : "CPU"} now`),
      createElement(Text, { dim: true }, `Game running: ${running}`),
      st.last_text ? createElement(Text, null, `Heard: “${st.last_text}”`) : null,
      st.last_result ? createElement(Text, { dim: true }, st.last_result) : null,
      st.busy ? createElement(PanelSectionRow, null,
        createElement(ButtonItem, { layout: "below", onClick: async () => { await cancelJob(); refresh(); } }, "Stop")) : null),
    st.enabled === false ? null : createElement(PanelSection, { title: "Talk button" },
      createElement(Text, { dim: true }, ptt),
      createElement(PanelSectionRow, null,
        createElement(ButtonItem, { layout: "below", onClick: async () => { await listenNow(); refresh(); } },
          st.listening ? "Stop listening" : "Talk now")),
      createElement(PanelSectionRow, null,
        createElement(ButtonItem, { layout: "below", disabled: learning, onClick: learn },
          learning ? "Press the button now…" : "Set push to talk button"))),
    st.enabled === false ? null : createElement(PanelSection, { title: "Watch and learn" },
      createElement(PanelSectionRow, null,
        createElement(ButtonItem, { layout: "below", onClick: () => setWatchOpen(!watchOpen) },
          watchOpen ? "Hide Watch and learn" : "Watch and learn")),
      watchOpen ? createElement(Text, { dim: true },
        (st.watch && st.watch.state === "recording")
          ? `Recording… ${st.watch.shots || 0} screens, ${st.watch.events || 0} actions.`
          : (st.watch && st.watch.state === "ready")
            ? "Demonstration saved. Press Explain and say the command for it."
            : `Learned commands: ${(st.watch && st.watch.learned) || 0}. Screenshots: ${(st.watch && st.watch.screenshots) || 0}. Start, do the action, End, then Explain.`) : null,
      watchOpen ? createElement(PanelSectionRow, null,
        createElement(ButtonItem, { layout: "below", disabled: watchBusy || (st.watch && st.watch.state === "recording"),
          onClick: async () => {
            setWatchBusy(true);
            try {
              const res = await watchStart();
              toast("Rory", (res && res.ok) ? "Watching. Do the action, then press End command." : ((res && res.error) || "Could not start recording."));
            } finally { setWatchBusy(false); refresh(); }
          } }, "Start command")) : null,
      watchOpen ? createElement(PanelSectionRow, null,
        createElement(ButtonItem, { layout: "below", disabled: watchBusy || !(st.watch && st.watch.state === "recording"),
          onClick: async () => {
            setWatchBusy(true);
            try {
              const res = await watchEnd();
              toast("Rory", (res && res.ok) ? "Recording stopped. Press Explain and say the command." : ((res && res.error) || "Could not stop recording."));
            } finally { setWatchBusy(false); refresh(); }
          } }, "End command")) : null,
      watchOpen ? createElement(PanelSectionRow, null,
        createElement(ButtonItem, { layout: "below", disabled: watchBusy || (!(st.watch && st.watch.state === "ready") && !st.explaining),
          onClick: async () => {
            setWatchBusy(true);
            try {
              const res = await watchExplain();
              const stopped = !!(res && res.data && res.data.stopped);
              toast("Rory", (res && res.ok)
                ? (stopped ? "Saving the command." : "Speak the command, then press Stop explaining.")
                : ((res && res.error) || "Could not start Explain."));
            } finally { setWatchBusy(false); refresh(); }
          } }, st.explaining ? "Stop explaining" : "Explain")) : null,
      watchOpen ? createElement(PanelSectionRow, null,
        createElement(ButtonItem, { layout: "below", disabled: watchBusy,
          onClick: async () => {
            setWatchBusy(true);
            try {
              const res = await watchClear();
              toast("Rory", (res && res.ok) ? "Cleared recorded commands and screenshots." : ((res && res.error) || "Could not clear recordings."));
            } finally { setWatchBusy(false); refresh(); }
          } }, "Clear recorded commands and screenshots")) : null),
    st.enabled === false ? null : createElement(PanelSection, { title: "Wake word" },
      createElement(PanelSectionRow, null,
        createElement(ToggleField, {
          label: "Listen for “Hey Rory”",
          description: "Keeps the mic open with a tiny offline recognizer (~150 MB RAM, ~2% of one core). Off = mic closed until you press the button.",
          checked: !!st.wake_word,
          onChange: async (value) => { await setConfig({ wake_word: value }); refresh(); },
        })),
      st.wake_error ? createElement(Text, null, st.wake_error) : null,
      createElement(PanelSectionRow, null,
        createElement(ToggleField, {
          label: "Sound cues",
          description: "Chime when listening starts and stops.",
          checked: !!st.sound_cues,
          onChange: async (value) => { await setConfig({ sound_cues: value }); refresh(); },
        })),
      createElement(PanelSectionRow, null,
        createElement(ToggleField, {
          label: "English voiceover",
          description: "Speak Answer me and game-info replies with the local Piper voice. Toasts still show either way.",
          checked: !!st.voiceover,
          onChange: async (value) => { await setConfig({ voiceover: value }); refresh(); },
        }))),
    st.enabled === false ? null : createElement(PanelSection, { title: "Speech recognition" },
      createElement(PanelSectionRow, null,
        createElement(DropdownItem, {
          label: "Speech model",
          rgOptions: [
            { data: "accurate", label: "Accurate (large-v3-turbo, ~3-4 s)" },
            { data: "fast", label: "Fast (small.en, ~1 s)" },
          ],
          selectedOption: st.stt_quality,
          onChange: async (opt) => { await setConfig({ stt_quality: opt.data }); refresh(); },
        })),
      createElement(PanelSectionRow, null,
        createElement(ToggleField, {
          label: "Debug mode",
          description: "Keep the audio, transcript and result of every request in ~/.local/share/voice-pilot/debug.",
          checked: !!st.debug,
          onChange: async (value) => { await setConfig({ debug: value }); refresh(); },
        }))),
    st.enabled === false ? null : createElement(PanelSection, { title: "Performance" },
      createElement(PanelSectionRow, null,
        createElement(DropdownItem, {
          label: "Speech + language model",
          rgOptions: MODES,
          selectedOption: st.inference,
          onChange: async (opt) => { await setConfig({ inference: opt.data }); refresh(); },
        })),
      createElement(PanelSectionRow, null,
        createElement(ToggleField, {
          label: "Menu agent uses GPU in-game",
          description: "The game is paused in its menu while the agent clicks, so the GPU is much faster (~5 s vs ~60 s per step).",
          checked: !!st.vision_gpu_in_game,
          onChange: async (value) => { await setConfig({ vision_gpu_in_game: value }); refresh(); },
        }))));
}

let plugin;
try {
  eventLoop();
  plugin = definePlugin(() => ({
    name: "Rory",
    titleView: createElement("div", { className: titleClass }, "Rory"),
    content: createElement(Boundary, null, createElement(Content)),
    icon: createElement(Icon),
    onDismount() { stopLoop = true; },
  }));
} catch (error) {
  console.error("Rory failed to start", error);
  plugin = definePlugin(() => ({
    name: "Rory",
    content: createElement("div", null, "Rory failed to start. Decky is still running."),
    icon: createElement(Icon),
    onDismount() {},
  }));
}

export default plugin;
