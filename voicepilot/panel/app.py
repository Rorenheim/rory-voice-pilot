"""Rory's panel as an app of its own. Works on any desktop, and in Game Mode as a non-Steam game."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading

from voicepilot import panel
from voicepilot.core import config

ID = "rory-panel"
HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Rory</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>html, body { margin: 0; height: 100%; background: #12161c; } #host { display: block; height: 100%; }</style>
</head><body><div id="host"></div></body></html>"""
START = """new QWebChannel(qt.webChannelTransport, (channel) => {
  window.__rory.start(document.getElementById("host"), (m) => channel.objects.host.message(m));
});"""


def run(argv: list[str]) -> int:
    try:
        from PySide6.QtCore import QFile, QIODevice, QObject, Qt, QUrl, Signal, Slot
        from PySide6.QtGui import QGuiApplication, QIcon
        from PySide6.QtWebChannel import QWebChannel
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
        from PySide6.QtWebEngineWidgets import QWebEngineView
        from PySide6.QtWidgets import QApplication
    except ImportError as error:
        print(f"The panel app needs PySide6 with its web view: pip install PySide6 ({error})", file=sys.stderr)
        return 1

    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True, name="panel").start()

    class Host(QObject):
        ready = Signal(str)

        @Slot(str)
        def message(self, text: str) -> None:
            async def work():
                script = await panel.answer(text)
                if script:
                    self.ready.emit(script)
            asyncio.run_coroutine_threadsafe(work(), loop)

    class Page(QWebEnginePage):
        def acceptNavigationRequest(self, url, kind, main_frame):  # noqa: N802 - Qt's name
            return url.scheme() in ("about", "data")  # the panel is one page; nothing else loads in it

    app = QApplication(argv)
    QGuiApplication.setDesktopFileName(ID)
    app.setApplicationName("Rory")
    icon = os.path.join(panel.PLUGIN, "assets", "logo.png")
    if os.path.exists(icon):
        app.setWindowIcon(QIcon(icon))
    profile = QWebEngineProfile(app)  # no name: nothing is stored
    page = Page(profile, app)
    host, channel = Host(), QWebChannel(page)
    channel.registerObject("host", host)
    page.setWebChannel(channel)
    host.ready.connect(page.runJavaScript)
    library = QFile(":/qtwebchannel/qwebchannel.js")
    library.open(QIODevice.OpenModeFlag.ReadOnly)
    script = bytes(library.readAll()).decode() + "\n" + panel.bundle() + "\n" + START
    page.loadFinished.connect(lambda ok: ok and page.runJavaScript(script))
    view = QWebEngineView()
    view.setPage(page)
    view.setWindowTitle("Rory")
    view.resize(480, 800)
    page.setHtml(HTML, QUrl("about:blank"))
    if os.environ.get("GAMESCOPE_WAYLAND_DISPLAY") or "--fullscreen" in argv:
        view.setZoomFactor(1.5)  # read from the sofa
        view.setWindowState(Qt.WindowState.WindowFullScreen)
    view.show()
    shot = next((a.split("=", 1)[1] for a in argv if a.startswith("--screenshot=")), "")
    if shot:  # used by the tests and the docs: draw, save, leave
        from PySide6.QtCore import QTimer

        QTimer.singleShot(3500, lambda: (view.grab().save(shot), app.quit()))
    code = app.exec()
    view.setPage(None)
    del page
    return code


def desktop_file() -> str:
    return os.path.expanduser(f"~/.local/share/applications/{ID}.desktop")


def install() -> str:
    """Add "Rory" to the app menu; from there it can also be added to Steam."""
    root = config.ROOT
    if any(c in root for c in '"`$%\\\n'):
        raise ValueError("the install folder's name has characters an app entry can't hold")
    path = desktop_file()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write("[Desktop Entry]\nType=Application\nName=Rory\nComment=Voice assistant for Steam and the desktop\n"
                     f'Exec=/usr/bin/env "PYTHONPATH={root}" python3 -m voicepilot.panel\n'
                     f"Icon={os.path.join(panel.PLUGIN, 'assets', 'logo.png')}\nCategories=Utility;\nTerminal=false\n")
    return path


def run_app() -> int:
    """The `rory-panel` command."""
    return main(sys.argv)


def main(argv: list[str]) -> int:
    if argv[1:2] == ["install"]:
        print("Added to the app menu:", install())
        return 0
    if argv[1:2] == ["remove"]:
        if os.path.exists(desktop_file()):
            os.unlink(desktop_file())
        print("Removed from the app menu.")
        return 0
    if argv[1:2] == ["add-to-steam"]:
        from voicepilot.integrations.steam_mcp import server

        install()
        result = asyncio.run(server.add_shortcut("Rory"))
        print("Rory is in your Steam library." if result.get("ok") else json.dumps(result))
        return 0 if result.get("ok") else 1
    return run(argv)
