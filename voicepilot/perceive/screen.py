"""Screenshots in Game Mode (gamescope) and on the KDE desktop, shrunk for the vision model."""

import base64
import hashlib
import io
import logging
import os
import subprocess
import time

from PIL import Image

from voicepilot.core import config
from voicepilot.control import session as live_session

log = logging.getLogger("voicepilot")

WIDTH = 1280
_LAST_SIZE = (1920, 1080)


def last_size() -> tuple[int, int]:
    return _LAST_SIZE


def _gamescope_socket() -> str | None:
    """Name of a live gamescope Wayland socket, if Game Mode is running."""
    return live_session.gamescope_socket()


def session() -> str:
    return live_session.session()


def _wait_for_file(path: str, timeout: float = 4) -> None:
    deadline = time.monotonic() + timeout
    last = -1
    while time.monotonic() < deadline:
        try:
            size = os.path.getsize(path)
        except OSError:
            size = -1
        if size > 0 and size == last:
            return
        last = size
        time.sleep(0.15)
    if last <= 0:
        raise RuntimeError("could not take a screenshot")


def _capture(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass
    sock = live_session.gamescope_socket()
    if sock or live_session.gamescope_pids():
        try:
            proc = live_session.gamescopectl(["screenshot", path], timeout=5)
        except (OSError, subprocess.TimeoutExpired, RuntimeError) as exc:
            raise RuntimeError(f"could not take a screenshot: {exc}") from exc
        try:
            _wait_for_file(path)
        except RuntimeError:
            detail = (proc.stderr or proc.stdout or "").strip() or f"exit {proc.returncode}"
            raise RuntimeError(f"could not take a screenshot: {detail}") from None
        return
    proc = live_session.run(["spectacle", "-b", "-n", "-f", "-o", path], timeout=10)
    try:
        _wait_for_file(path)
    except RuntimeError:
        detail = (proc.stderr or proc.stdout or "").strip() or f"exit {proc.returncode}"
        raise RuntimeError(f"could not take a screenshot: {detail}") from None


def save(path: str) -> str:
    """Write a full screenshot to path and return it."""
    global _LAST_SIZE
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    _capture(path)
    try:
        with Image.open(path) as img:  # reads the header only; Game Mode's pointer needs the real size of the screen
            _LAST_SIZE = img.size
    except OSError:
        pass
    return path


def _preview(path: str) -> tuple[bytes, str]:
    global _LAST_SIZE
    with Image.open(path) as img:
        img = img.convert("RGB")
        if img.width > 0 and img.height > 0:
            _LAST_SIZE = (img.width, img.height)
        if img.width > WIDTH:
            img = img.resize((WIDTH, round(img.height * WIDTH / img.width)), Image.LANCZOS)
        thumb = img.resize((32, 18)).convert("L").tobytes()
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=False)
    digest = hashlib.sha1(bytes(b // 16 for b in thumb)).hexdigest()[:12]
    return buf.getvalue(), digest


def grab() -> tuple[str, str]:
    """(base64 PNG for the model, short hash to spot an unchanged screen)."""
    path = os.path.join(config.RUNTIME_DIR, "voice-pilot-shot.png")
    _capture(path)
    png, digest = _preview(path)
    try:
        os.remove(path)
    except OSError:
        pass
    return base64.b64encode(png).decode("ascii"), digest


def save_preview(path: str) -> str:
    """Write a 1280-wide screenshot and return its coarse hash."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".full.png"
    _capture(tmp)
    png, digest = _preview(tmp)
    with open(path, "wb") as handle:
        handle.write(png)
    try:
        os.remove(tmp)
    except OSError:
        pass
    return digest


def without_pill(image):
    """The screenshot with Rory's own pill blacked out. It names the target of the step ("Clicking Sound"), so it would be
    the first thing found, and clicked, and its animation would count as a change on screen."""
    import json

    path = os.path.join(config.RUNTIME_DIR, "rory-hud.sock.rect")
    try:
        with open(path, encoding="utf-8") as handle:
            told = json.load(handle)
        os.kill(int(told["pid"]), 0)
        left, top, right, bottom = (float(v) for v in told["rect"])
    except (OSError, ValueError, TypeError, KeyError):
        return image  # no pill on screen
    w, h = image.size
    image.paste((0, 0, 0), (int(left * w), int(top * h), int(right * w), int(bottom * h)))
    return image
