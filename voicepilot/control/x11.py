"""Opening an X11 display with python-xlib, which leaves out one thing libX11 does.

Display servers like KDE's write a "wild" entry in the authorization file, valid whatever the computer is called.
python-xlib only looks for an entry with the exact host name, and is refused once that differs."""

from __future__ import annotations

import os

FAMILY_WILD = 65535


def wild_cookie(entries, number: int) -> tuple[bytes, bytes] | None:
    for family, _address, display, name, data in entries:
        if family == FAMILY_WILD and display in (b"", str(number).encode()) and name == b"MIT-MAGIC-COOKIE-1":
            return name, data
    return None


def open_display(name: str, authority: str = ""):
    from Xlib import display, error, xauth

    if authority:
        os.environ["XAUTHORITY"] = authority  # python-xlib reads it from here
    if not getattr(xauth.Xauthority, "_rory_wild", False):
        exact = xauth.Xauthority.get_best_auth

        def get_best_auth(self, family, address, dispno, types=(b"MIT-MAGIC-COOKIE-1",)):
            try:
                return exact(self, family, address, dispno, types)
            except error.XNoAuthError:
                found = wild_cookie(self.entries, dispno)
                if found is None:
                    raise
                return found

        xauth.Xauthority.get_best_auth, xauth.Xauthority._rory_wild = get_best_auth, True
    return display.Display(name)
