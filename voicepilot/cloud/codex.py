"""A ChatGPT plan through the official Codex CLI (`npm i -g @openai/codex`, then `codex login`).

Each model turn is one `codex exec` run in an empty temp folder with a read-only sandbox. Rory's tools
are listed in the prompt and the answer is forced into a JSON schema, so Codex only decides; Rory acts.
Startup costs a few seconds per turn, so this is slower than an API key."""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time

from voicepilot.cloud import convert
from voicepilot.cloud.errors import CloudError

log = logging.getLogger("voicepilot")
DEFAULT_MODEL = ""  # Codex's own default for the signed-in plan
_status_cache: tuple[float, bool] = (0.0, False)
_login: dict = {}

PREAMBLE = ("You are the decision model inside Rory, a voice assistant on the user's PC. "
            "Do not run commands, read files or use any tool of your own: reply only with the JSON the "
            "output schema asks for. Rory carries out the tool calls you choose.")


def binary() -> str:
    found = shutil.which("codex")
    if found:
        return found
    home = os.path.expanduser("~")
    for path in (os.path.join(home, ".local", "bin", "codex"), os.path.join(home, ".npm-global", "bin", "codex"),
                 "/usr/local/bin/codex"):
        if os.access(path, os.X_OK):
            return path
    return ""


def installed() -> bool:
    return bool(binary())


def signed_in(refresh: bool = False) -> bool:
    """`codex login status` exits 0 when signed in. Cached for a minute: it runs before every turn."""
    global _status_cache
    when, value = _status_cache
    if not refresh and time.monotonic() - when < 60:
        return value
    exe = binary()
    value = False
    if exe:
        try:
            value = subprocess.run([exe, "login", "status"], capture_output=True, timeout=15).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            value = False
    _status_cache = (time.monotonic(), value)
    return value


def login(wait: float = 30) -> dict:
    """Start `codex login --device-auth` and return the URL and code to show the user.
    The process keeps running in the background until the user finishes on their phone or PC."""
    exe = binary()
    if not exe:
        raise CloudError("Codex CLI is not installed. Run: npm i -g @openai/codex")
    proc = _login.get("proc")
    if proc is not None and proc.poll() is None and _login.get("url"):
        return {"url": _login["url"], "code": _login.get("code", ""), "running": True}
    proc = subprocess.Popen([exe, "login", "--device-auth"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    _login.clear()
    _login["proc"] = proc
    found = threading.Event()

    def read():
        for line in proc.stdout:
            clean = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", line)
            url = re.search(r"https://\S+", clean)
            code = re.search(r"\b[A-Z0-9]{4,}-[A-Z0-9]{4,}\b", clean)
            if url and not _login.get("url"):
                _login["url"] = url.group(0).rstrip(".,)")
            if code and not _login.get("code"):
                _login["code"] = code.group(0)
            if _login.get("url") and _login.get("code"):
                found.set()
        proc.wait()
        signed_in(refresh=True)
        found.set()

    threading.Thread(target=read, daemon=True, name="codex-login").start()
    found.wait(wait)
    if not _login.get("url"):
        raise CloudError("Codex did not print a sign-in link. Run `codex login` in a terminal instead.")
    return {"url": _login["url"], "code": _login.get("code", ""), "running": proc.poll() is None}


def logout() -> None:
    exe = binary()
    if exe:
        subprocess.run([exe, "logout"], capture_output=True, timeout=15)
    signed_in(refresh=True)


def tool_schema(specs: list[dict]) -> dict:
    names = [t["name"] for t in convert.tool_specs(specs)]
    return {
        "type": "object",
        "properties": {
            "content": {"type": "string"},
            "tool_calls": {"type": "array", "items": {
                "type": "object",
                "properties": {"name": {"type": "string", "enum": names},
                               "arguments_json": {"type": "string"}},
                "required": ["name", "arguments_json"],
                "additionalProperties": False}},
        },
        "required": ["content", "tool_calls"],
        "additionalProperties": False,
    }


TEXT_SCHEMA = {"type": "object", "properties": {"content": {"type": "string"}}, "required": ["content"],
               "additionalProperties": False}


def prompt(msgs: list[dict], specs: list[dict] | None) -> str:
    parts = [PREAMBLE]
    system = convert.system_text(msgs)
    if system:
        parts.append("# Instructions\n" + system)
    if specs:
        listing = json.dumps(convert.tool_specs(specs), ensure_ascii=False)
        parts.append("# Tools you can call\nPut each call in tool_calls with arguments_json holding a JSON object "
                     "string for its parameters. Leave tool_calls empty to reply in content instead.\n" + listing)
    image_no = 0
    lines = []
    for turn in convert.turns(msgs):
        note = ""
        if turn["images"]:
            first = image_no + 1
            image_no += len(turn["images"])
            note = f" [attached image {first}" + (f"-{image_no}" if image_no > first else "") + "]"
        lines.append(f"{turn['role'].upper()}{note}: {turn['text']}")
    parts.append("# Conversation\n" + "\n\n".join(lines))
    return "\n\n".join(parts)


def _clean(value):
    """Strict schemas turned optional fields into nullable ones; drop the nulls again."""
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def parse(text: str, specs: list[dict] | None, schema: dict | None) -> dict:
    data = convert.parse_json(text)
    if data is None:
        raise CloudError("Codex gave an unreadable answer")
    if specs:
        calls = []
        for call in data.get("tool_calls") or []:
            try:
                args = json.loads(call.get("arguments_json") or "{}")
            except ValueError:
                args = {}
            calls.append({"name": call.get("name", ""), "arguments": args if isinstance(args, dict) else {}})
        return {"content": str(data.get("content") or "").strip(), "tool_calls": calls}
    if schema:
        return {"content": json.dumps(_clean(data)), "tool_calls": []}
    return {"content": str(data.get("content") or "").strip(), "tool_calls": []}


def command(exe: str, folder: str, schema_path: str, out_path: str, images: list[str], model: str) -> list[str]:
    cmd = [exe, "exec", "--skip-git-repo-check", "--sandbox", "read-only", "--ephemeral",
           "-C", folder, "--output-schema", schema_path, "-o", out_path]
    if model:
        cmd += ["-m", model]
    for path in images:
        cmd += ["-i", path]
    return cmd  # no prompt argument: codex exec reads it from stdin


def chat(model: str, msgs: list[dict], specs: list[dict] | None, schema: dict | None,
         max_tokens: int, timeout: float, effort: str) -> dict:
    from voicepilot.core.tasks import current_token

    exe = binary()
    if not exe:
        raise CloudError("Codex CLI is not installed. Run: npm i -g @openai/codex")
    token = current_token()
    token.check()
    if specs:
        out_schema = tool_schema(specs)
    elif schema:
        out_schema = convert.strict(schema, require_all=True)
    else:
        out_schema = TEXT_SCHEMA
    with tempfile.TemporaryDirectory(prefix="rory-codex-") as folder:
        import base64

        images = []
        for turn in convert.turns(msgs):
            for img in turn["images"]:
                path = os.path.join(folder, f"image{len(images) + 1}.png")
                with open(path, "wb") as f:
                    f.write(base64.b64decode(img))
                images.append(path)
        schema_path = os.path.join(folder, "schema.json")
        with open(schema_path, "w", encoding="utf-8") as f:
            json.dump(out_schema, f)
        out_path = os.path.join(folder, "answer.txt")
        cmd = command(exe, folder, schema_path, out_path, images, model)
        if effort:
            cmd[2:2] = ["-c", f'model_reasoning_effort="{effort}"']
        proc = subprocess.Popen(cmd, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE, text=True)
        remove = token.on_cancel(proc.kill)
        try:
            _, err = proc.communicate(prompt(msgs, specs), timeout=timeout)
        except subprocess.TimeoutExpired as error:
            proc.kill()
            proc.communicate()
            raise CloudError("Codex took too long") from error
        finally:
            remove()
        token.check()
        if proc.returncode != 0:
            tail = (err or "").strip().splitlines()[-1:] or [""]
            if re.search(r"log ?in|auth|unauthori", err or "", re.I):
                signed_in(refresh=True)
                raise CloudError("Codex isn't signed in. Run: codex login")
            raise CloudError(f"Codex failed: {tail[0][:200]}")
        try:
            with open(out_path, encoding="utf-8") as f:
                text = f.read()
        except OSError as error:
            raise CloudError("Codex gave no answer") from error
    return parse(text, specs, schema)
