"""Rory Decky backend: a thin relay to the voice-pilot user service on 127.0.0.1."""

import asyncio
import json
import os
import pwd
import urllib.error
import urllib.request


def _log(message: str) -> None:
    try:
        import decky
        decky.logger.info(message)
    except Exception:
        pass


def _uid() -> int:
    home = os.environ.get("DECKY_USER_HOME") or ""
    for entry in pwd.getpwall():
        if home and entry.pw_dir == home:
            return entry.pw_uid
    return os.getuid() if os.getuid() != 0 else 1000


def _state() -> dict:
    with open(f"/run/user/{_uid()}/voice-pilot.json", "r", encoding="utf-8") as handle:
        return json.load(handle)


def _call(method: str, params: dict | None = None, timeout: float = 5) -> dict:
    try:
        state = _state()
    except (OSError, json.JSONDecodeError):
        return {"ok": False, "error": "The Rory service is not running.", "data": None}
    request = urllib.request.Request(
        f"http://127.0.0.1:{int(state['port'])}/api/{method}",
        data=json.dumps(params or {}).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-VP-Token": str(state["token"])},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read().decode("utf-8"))
        except Exception:
            return {"ok": False, "error": f"Service error {exc.code}.", "data": None}
    except (OSError, ValueError):
        return {"ok": False, "error": "The Rory service did not answer.", "data": None}


async def _relay(method: str, params: dict | None = None, timeout: float = 5) -> dict:
    try:
        return await asyncio.to_thread(_call, method, params, timeout)
    except Exception:
        return {"ok": False, "error": "Rory hit an error. Decky is still running.", "data": None}


# ---------------------------------------------------------------- first-run setup
# The Setup button runs setup/vp_setup.py with the system python3, as the desktop
# user, in its own session so it keeps going if the panel closes or Decky reloads.

_HERE = os.path.dirname(os.path.abspath(__file__))
_SETUP_SCRIPT = os.path.join(_HERE, "setup", "vp_setup.py")


def _home() -> str:
    return os.environ.get("DECKY_USER_HOME") or os.path.expanduser("~")


def _setup_file() -> str:
    return os.path.join(_home(), ".local", "share", "ror-voice-pilot", "setup.json")


def _pid_alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, TypeError, ValueError):
        return False


def _setup_state() -> dict:
    try:
        with open(_setup_file(), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {"running": False, "done": False, "error": "", "started": False}
    if data.get("running") and not _pid_alive(data.get("pid")):
        data.update(running=False, error=data.get("error") or "Setup stopped before it finished. Press Setup to continue.")
    data["started"] = True
    return data


def _clean_env() -> dict:
    """Undo Decky's PyInstaller environment so the system python3 uses system libraries."""
    env = dict(os.environ)
    original = env.pop("LD_LIBRARY_PATH_ORIG", None)
    env.pop("LD_LIBRARY_PATH", None)
    if original:
        env["LD_LIBRARY_PATH"] = original
    for key in ("PYTHONHOME", "PYTHONPATH", "SSL_CERT_FILE", "_MEIPASS2", "_PYI_APPLICATION_HOME_DIR",
                "_PYI_ARCHIVE_FILE", "_PYI_PARENT_PROCESS_LEVEL"):
        env.pop(key, None)
    env["HOME"] = _home()
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{_uid()}")
    return env


def _start_setup() -> dict:
    import subprocess
    if os.getuid() == 0:
        return {"ok": False, "error": "Decky runs this plugin as root, so setup would install for the wrong user.", "data": None}
    if not os.path.isfile(_SETUP_SCRIPT):
        return {"ok": False, "error": "This copy has no setup program. See the README, or run: python3 -m voicepilot.cli doctor", "data": None}
    state = _setup_state()
    if state.get("running"):
        return {"ok": True, "error": None, "data": state}
    python = "/usr/bin/python3" if os.path.exists("/usr/bin/python3") else "python3"
    os.makedirs(os.path.dirname(_setup_file()), exist_ok=True)
    log = open(os.path.join(os.path.dirname(_setup_file()), "setup.log"), "ab")
    try:
        subprocess.Popen([python, "-I", _SETUP_SCRIPT, _HERE, _setup_file()], env=_clean_env(),
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    finally:
        log.close()
    return {"ok": True, "error": None, "data": {"running": True, "started": True, "label": "Starting", "detail": ""}}


class Plugin:
    async def _main(self):
        _log("voice pilot plugin started")

    async def _unload(self):
        _log("voice pilot plugin stopped")

    async def _uninstall(self):
        _log("voice pilot plugin removed")

    async def status(self):
        return await _relay("status")

    async def next_events(self, since: int = 0):
        return await _relay("events", {"since": int(since or 0), "timeout": 20}, timeout=25)

    async def set_config(self, changes: dict | None = None):
        return await _relay("config_set", changes if isinstance(changes, dict) else {})

    async def learn_ptt(self):
        return await _relay("learn_ptt", {"timeout": 10}, timeout=14)

    async def listen(self):
        return await _relay("listen")

    async def cancel(self):
        return await _relay("cancel")

    async def models(self):
        return await _relay("models")

    async def cloud_status(self):
        return await _relay("cloud_status", timeout=20)

    async def cloud_set(self, provider: str | None = None, model: str | None = None, key: str = "",
                        key_for: str = "", effort: str | None = None, options: dict | None = None):
        params = {"key": str(key or ""), "key_for": str(key_for or "")}
        if provider is not None:
            params["provider"] = str(provider)
        if model is not None:
            params["model"] = str(model)
        if effort is not None:
            params["effort"] = str(effort)
        if isinstance(options, dict):
            params.update({k: options[k] for k in ("base_url", "scope", "send_screenshots", "monthly_limit_usd") if k in options})
        return await _relay("cloud_set", params, timeout=20)

    async def cloud_login(self):
        return await _relay("cloud_login", timeout=40)

    async def cloud_logout(self, provider: str = ""):
        return await _relay("cloud_logout", {"provider": str(provider or "")}, timeout=20)

    async def say(self, text: str = ""):
        return await _relay("say", {"text": str(text or "")})

    async def tasks(self, limit: int = 30):
        return await _relay("tasks", {"limit": int(limit or 30)})

    async def task(self, id: int = 0):  # noqa: A002 - matches the API field
        return await _relay("task", {"id": int(id or 0)})

    async def approve(self, id: int = 0, yes: bool = False):  # noqa: A002
        return await _relay("approve", {"id": int(id or 0), "yes": bool(yes)})

    async def initialize(self):
        return await _relay("initialize", timeout=60)

    async def discovery(self):
        return await _relay("discovery")

    async def memory(self):
        return await _relay("memory")

    async def memory_change(self, kind: str = "", id: int = 0, action: str = "", enabled: bool = False):  # noqa: A002
        return await _relay("memory_change", {"kind": str(kind), "id": int(id or 0), "action": str(action),
                                              "enabled": bool(enabled)})

    async def help(self, topic: str = ""):  # noqa: A003 - plugin method name
        return await _relay("help", {"topic": str(topic or "")})

    async def notes(self):
        return await _relay("notes")

    async def setup_questions(self):
        return await _relay("setup_questions")

    async def setup_answer(self, key: str = "", value: str = ""):
        return await _relay("setup_answer", {"key": str(key), "value": str(value)})

    async def setup_scan(self):
        return await _relay("initialize")

    async def knows(self):
        return await _relay("knows")

    async def gaps(self):
        return await _relay("gaps")

    async def reminders(self):
        return await _relay("reminders")

    async def saved(self):
        return await _relay("saved")

    async def saved_delete(self, kind: str = "", name: str = ""):
        return await _relay("saved_delete", {"kind": str(kind), "name": str(name)})

    async def reminder_cancel(self, words: str = ""):
        return await _relay("reminder_cancel", {"words": str(words)})

    async def note_save(self, id: int = 0, title: str = "", body: str = "", scope: str = "global"):  # noqa: A002
        return await _relay("note_save", {"id": int(id or 0), "title": str(title), "body": str(body),
                                          "scope": str(scope or "global")})

    async def note_delete(self, id: int = 0):  # noqa: A002
        return await _relay("note_delete", {"id": int(id or 0)})

    async def voice_try(self, voice: str = ""):
        return await _relay("voice_try", {"voice": str(voice or "")})

    async def note_show(self, id: int = 0):  # noqa: A002
        return await _relay("note_show", {"id": int(id or 0)})

    async def note_hide(self):
        return await _relay("note_hide")

    async def requests(self, limit: int = 30, offset: int = 0):
        return await _relay("requests", {"limit": int(limit or 30), "offset": int(offset or 0)})

    async def request(self, id: str = ""):  # noqa: A002 - matches the API field
        return await _relay("request", {"id": str(id or "")})

    async def learned(self):
        return await _relay("learned")

    async def learned_delete(self, id: str = ""):  # noqa: A002
        return await _relay("learned_delete", {"id": str(id or "")})

    async def learned_run(self, id: str = ""):  # noqa: A002
        return await _relay("learned_run", {"id": str(id or "")})

    async def watch_start(self):
        return await _relay("watch_start", timeout=8)

    async def watch_end(self):
        return await _relay("watch_end", timeout=20)

    async def watch_explain(self, text: str = ""):
        return await _relay("watch_explain", {"text": str(text or "")}, timeout=8)

    async def watch_clear(self):
        return await _relay("watch_clear", timeout=8)

    async def setup_status(self):
        try:
            return {"ok": True, "error": None, "data": await asyncio.to_thread(_setup_state)}
        except Exception:
            return {"ok": False, "error": "Could not read the setup progress.", "data": None}

    async def setup_start(self):
        try:
            return await asyncio.to_thread(_start_setup)
        except Exception as exc:
            return {"ok": False, "error": f"Setup could not start ({type(exc).__name__}).", "data": None}
