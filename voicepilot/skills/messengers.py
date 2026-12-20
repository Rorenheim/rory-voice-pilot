"""Draft a messenger message, then send it only after a second confirm command."""

from __future__ import annotations

import logging
import re
import threading
import time

from voicepilot.skills import desktop
from voicepilot.control.uinput import devices, typeable

log = logging.getLogger("voicepilot")

_lock = threading.Lock()
_pending: dict | None = None

_CONFIRM = re.compile(
    r"^\W*(yes[,.]?\s+)?(please\s+)?(send( it| that| the message)?|confirm( send)?|do it)\W*$",
    re.I,
)
_CANCEL = re.compile(
    r"^\W*(cancel|never ?mind|don't send|do not send|stop|forget it)\W*$",
    re.I,
)


def pending() -> dict | None:
    with _lock:
        return dict(_pending) if _pending else None


def clear() -> None:
    global _pending
    with _lock:
        _pending = None


def looks_like_confirm(text: str) -> bool:
    return bool(_CONFIRM.match(text or ""))


def looks_like_cancel(text: str) -> bool:
    return bool(_CANCEL.match(text or ""))


def _type(text: str) -> None:
    if typeable(text):
        devices.type_text(text)
        return
    from voicepilot.skills import games  # noqa: F401
    from htpc_core import clipboard

    result = clipboard.set_text({"text": text, "confirm": "do-it"})
    if not result.get("ok"):
        raise RuntimeError("could not put the text on the clipboard")
    devices.paste()


def _open_telegram() -> tuple[bool, str]:
    ok, message = desktop.open_app("Telegram")
    if not ok:
        return False, message
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if desktop.focus_app("Telegram"):
            time.sleep(0.35)
            if desktop.click_window("Telegram", 0.55, 0.50):
                time.sleep(0.2)
                return True, "Telegram is open."
        time.sleep(0.3)
    return False, "Telegram did not open a window."


def _contact_already_open(contact: str) -> bool:
    window = desktop.find_window("Telegram")
    if not window:
        return False
    caption = desktop._norm(str(window.get("caption") or ""))
    wanted = desktop._norm(contact)
    return bool(wanted) and wanted in caption


def draft(app: str, contact: str, text: str) -> tuple[bool, str]:
    app_name = (app or "Telegram").strip() or "Telegram"
    contact = (contact or "").strip()
    text = (text or "").strip()
    if not contact:
        return False, "Say who the message is for."
    if not text:
        return False, "Say what the message should be."
    if "discord" in app_name.lower():
        return False, "Discord text messages are not supported yet. Use Telegram."

    opened, message = _open_telegram()
    if not opened:
        return False, message

    if not _contact_already_open(contact):
        # Telegram's chat-list search sits at the top of the left column.
        if not desktop.click_window("Telegram", 0.16, 0.07):
            return False, "Could not reach Telegram search."
        time.sleep(0.25)
        devices.key("ctrl+a")
        time.sleep(0.1)
        _type(contact)
        time.sleep(1.0)
        devices.key("enter")
        time.sleep(0.7)
        if not _contact_already_open(contact):
            return False, f'Could not open the Telegram chat for "{contact}".'

    if not desktop.click_window("Telegram", 0.62, 0.94):
        return False, "Could not reach the Telegram message box."
    time.sleep(0.2)
    _type(text)
    time.sleep(0.2)

    global _pending
    with _lock:
        _pending = {"app": "Telegram", "contact": contact, "text": text}
    return True, f'Drafted "{text}" to {contact}. Say "send it" to send, or "cancel".'


def confirm() -> tuple[bool, str]:
    draft_now = pending()
    if not draft_now:
        return False, "There is no message waiting to send."
    if not desktop.focus_app(draft_now["app"]):
        return False, f"{draft_now['app']} is not open, so the message was not sent."
    time.sleep(0.25)
    if not desktop.click_window(draft_now["app"], 0.62, 0.94):
        return False, "Could not reach the Telegram message box, so nothing was sent."
    time.sleep(0.15)
    devices.key("enter")
    clear()
    return True, f"Sent \"{draft_now['text']}\" to {draft_now['contact']}."


def cancel() -> tuple[bool, str]:
    draft_now = pending()
    clear()
    if draft_now:
        try:
            desktop.focus_app(draft_now["app"])
            desktop.click_window(draft_now["app"], 0.62, 0.94)
            devices.key("ctrl+a")
            devices.key("backspace")
        except Exception:
            log.info("could not clear the Telegram draft field")
        return True, f"Cancelled the message to {draft_now['contact']}."
    return False, "There is no message waiting to send."
