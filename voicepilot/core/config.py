"""Settings in ~/.config/voice-pilot/config.json, with defaults for anything missing."""

import json
import os
import threading

HOME = os.environ.get("VP_HOME") or os.path.expanduser("~")
CONFIG_DIR = os.path.join(HOME, ".config", "voice-pilot")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
HINTS_DIR = os.path.join(CONFIG_DIR, "hints")
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RUNTIME_DIR = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
STATE_FILE = os.path.join(RUNTIME_DIR, "voice-pilot.json")
HOST = "127.0.0.1"
PORT = 39242

DEFAULTS = {
    # Push-to-talk: every key code in "codes" held at once on the device named "device".
    # device "" means any device. Empty codes means push-to-talk is off until learned.
    "ptt": {"device": "", "codes": []},
    # auto: GPU when no game runs, CPU while one does. Or "gpu" / "cpu" always.
    "inference": "auto",
    # The vision agent runs while the game sits in a menu, so it may use the GPU in-game.
    "vision_gpu_in_game": True,
    "llm_model": "qwen3.5:4b",
    # How long the text model stays loaded after the last command (Ollama keep_alive).
    # Follow-up commands within this window skip the 2-4 s model load.
    "llm_keep_alive": "3m",
    "vision_model": "qwen3.5:4b",
    # Plans multi-step requests, fixes misheard names and drives the screen (sees screenshots).
    "agent_model": "qwen3.5:4b",
    # bigger_model switches agent_model_desktop on: it then replaces agent_model on the desktop while no game runs
    # and it fits in the free video memory. Off unless the user wants it: slower and about 7.5 GB.
    "bigger_model": False,
    # a model trained to choose from lists (Intern-Decision) for the screen agent's yes/no and which-one questions; "" = the agent model
    "decision_model": "",
    "agent_model_desktop": "qwen3.5:9b",
    # Main agent and screenshot calls in the cloud instead of Ollama (voicepilot/cloud). provider: "" = local,
    # "anthropic" (API key), "openai" (API key), "codex" (ChatGPT plan via the Codex CLI). model "" = provider
    # default. effort: reasoning effort ("" = provider default). fallback_local: use Ollama if the cloud fails.
    # "compatible" = any server with the OpenAI chat format at base_url (OpenRouter, LM Studio, vLLM, ...).
    # scope: "agent" = planning and screenshots, "all" = every model call, so Ollama is not needed.
    # send_screenshots false = pictures of the screen never leave this PC (they go to the local model).
    # monthly_limit_usd 0 = no limit. price = {"input", "output"} per million tokens for models Rory has no price for.
    "cloud": {"provider": "", "model": "", "effort": "low", "fallback_local": True, "base_url": "", "scope": "agent",
              "send_screenshots": True, "monthly_limit_usd": 0, "price": None},
    # Rory's panel in Steam's Quick Access menu without Decky: "auto" = when Decky isn't showing it, "on", "off".
    "steam_panel": "auto",
    # "regular" = the user's own signed-in browser, operated through the screen tools; "rory" = Rory's own
    # Chrome profile driven over DevTools (needs a one-time Google sign-in there).
    "browser": "regular",
    # Pill and note card size on top of the automatic TV sizing (0.5 to 2.0).
    "hud_scale": 1.0,
    # Desktop computer use through kwin-mcp on KDE Plasma Wayland: "auto" or "off".
    "kwin_mcp": "auto",
    "ollama_url": "http://127.0.0.1:11434",
    # Store installs put a static whisper-cli in ROOT/bin; source checkouts build it in vendor/.
    "whisper_bin": next((p for p in (os.path.join(ROOT, "bin", "whisper-cli"),
                                     os.path.join(ROOT, "vendor", "whisper.cpp", "build", "bin", "whisper-cli"))
                         if os.path.isfile(p)), os.path.join(ROOT, "bin", "whisper-cli")),
    "whisper_server_bin": os.path.join(ROOT, "vendor", "whisper.cpp", "build", "bin", "whisper-server"),
    "whisper_model": os.path.join(ROOT, "models", "ggml-large-v3-turbo-q5_0.bin"),
    "whisper_model_fast": os.path.join(ROOT, "models", "ggml-small.en-q5_1.bin"),
    # accurate = large-v3-turbo (~3-4 s per command on CPU), fast = small.en (~1 s)
    # "fast" = small.en (resident ~300 MB, ~1 s); "accurate" = large-v3-turbo (~650 MB, ~3x slower).
    # small.en with the vocabulary prompt matched turbo on the saved recordings.
    "stt_quality": "fast",
    "whisper_threads": 8,
    # CPU threads for whisper and Ollama while a game runs, so the game keeps some cores.
    "cpu_threads_in_game": 6,
    "mic": "",  # PipeWire node name; "" is the default source
    "max_record_s": 30,
    # Seconds of quiet that end a command, once Silero has heard ~1 s of speech. 0.6 s cut people off
    # mid-thought; 1.2 s, and up to 2 s when the last words sound unfinished ("...and", "...then").
    "end_silence_s": 1.2,
    # The conversation thread: follow-ups and corrections refer back to it until this long idle.
    "thread_idle_s": 90,
    # After Rory asked something, listen at least 8 s, or this long, for the answer without the wake word.
    "followup_s": 6,
    # After every spoken command, keep listening this long for the next one without the wake word. 0 = off.
    "chat_s": 10,
    # Web searches ({q} = the words).
    "search_url": "https://www.google.com/search?q={q}",
    # Pause allowed before a real command starts (e.g. after "Hey Rory", waiting for the chime).
    "start_silence_s": 2.0,
    # Master switch. Off stops the mic, wake word, and unloads every model.
    "enabled": True,
    # "Hey Rory" wake word (always-on mic + small Vosk model while switched on).
    "wake_word": False,
    "vosk_model": os.path.join(ROOT, "models", "vosk-model-small-en-us-0.15"),
    # Chime when listening starts and stops.
    "sound_cues": True,
    # Say answers out loud.
    "voiceover": True,
    # Who says them: a voice from voice/kokoro.py, or "piper".
    "voice": "af_heart",
    # Progress pill over games and the desktop (hud/hud.py). Off: toasts and notifications.
    "hud": True,
    # Keep audio + transcript + intent of every request in ~/.local/share/voice-pilot/debug.
    "debug": False,
    "vision_max_steps": 8,
    # Seconds a command may keep trying before Rory asks the user to rephrase or help.
    "stall_s": 150,
}

_lock = threading.Lock()
_cache: dict | None = None


def _merge(base: dict, extra: dict) -> dict:
    out = dict(base)
    for key, value in extra.items():
        if key in out and isinstance(out[key], dict) and isinstance(value, dict):
            out[key] = _merge(out[key], value)
        elif key in base:
            out[key] = value
    return out


def load() -> dict:
    global _cache
    with _lock:
        if _cache is None:
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as handle:
                    data = json.load(handle)
                _cache = _merge(DEFAULTS, data if isinstance(data, dict) else {})
            except (OSError, json.JSONDecodeError):
                _cache = _merge(DEFAULTS, {})
        return json.loads(json.dumps(_cache))


def update(changes: dict) -> dict:
    global _cache
    current = load()
    merged = _merge(current, changes or {})
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = CONFIG_FILE + ".tmp"
    # Save only what differs from the defaults, so improved defaults reach existing setups.
    changed = {k: v for k, v in merged.items() if v != DEFAULTS.get(k)}
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(changed, handle, indent=2)
    os.replace(tmp, CONFIG_FILE)
    with _lock:
        _cache = merged
    return load()
