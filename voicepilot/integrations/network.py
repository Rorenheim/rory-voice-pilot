"""Network state and saved Wi-Fi networks through NetworkManager (nmcli). Never handles passwords."""

from __future__ import annotations

import re
import subprocess

from voicepilot.agent.tools import tool


def _nm(*args: str, timeout: float = 15) -> tuple[bool, str]:
    try:
        out = subprocess.run(["nmcli", "-t", *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        return False, "NetworkManager (nmcli) is not installed"
    except subprocess.TimeoutExpired:
        raise TimeoutError("NetworkManager did not answer in time") from None
    return out.returncode == 0, (out.stdout if out.returncode == 0 else out.stderr or out.stdout).strip()


def _fields(line: str) -> list[str]:
    return [p.replace("\\:", ":") for p in re.split(r"(?<!\\):", line)]


@tool("network_status", "system", "Is this PC online, over what (cable or Wi-Fi), and which networks are in range.")
def status() -> dict:
    ok, out = _nm("-f", "TYPE,STATE,CONNECTION", "device")
    if not ok:
        return {"ok": False, "error": out}
    links = [_fields(x) for x in out.splitlines()]
    active = [{"kind": {"ethernet": "cable"}.get(k, k), "network": name} for k, state, name in
              (x for x in links if len(x) == 3) if state == "connected" and k in ("ethernet", "wifi")]
    _, reach = _nm("networking", "connectivity")
    result = {"ok": True, "online": reach == "full", "connected": active}
    if any(x[0] == "wifi" for x in links):
        _, radio = _nm("radio", "wifi")
        result["wifi"] = "off" if radio == "disabled" else "on"
        ok, seen = _nm("-f", "SSID,SIGNAL", "device", "wifi", "list", "--rescan", "no")
        if ok:
            best: dict[str, int] = {}
            for x in map(_fields, seen.splitlines()):
                if len(x) == 2 and x[0]:
                    best[x[0]] = max(best.get(x[0], 0), int(x[1] or 0))
            result["in_range"] = [{"network": n, "signal_percent": p} for n, p in
                                  sorted(best.items(), key=lambda i: -i[1])[:8]]
    return result


@tool("network_connect", "system", "Connect to a Wi-Fi network this PC already knows.", {"network": {"type": "string"}},
      ["network"], permission="sensitive")
def connect(network: str) -> dict:
    ok, out = _nm("-f", "NAME,TYPE", "connection", "show")
    known = [x[0] for x in map(_fields, out.splitlines()) if ok and len(x) == 2 and "wireless" in x[1]]
    name = next((n for n in known if n.lower() == network.lower()), None)
    if name is None:
        return {"ok": False, "error": f"{network} is not a saved network; connect to it once in the settings, "
                                      "so its password stays with you"}
    ok, out = _nm("connection", "up", "id", name, timeout=40)
    return {"ok": ok, "verified": ok, "network": name, **({} if ok else {"error": out[:200]})}


@tool("network_wifi", "system", "Turn Wi-Fi on or off.", {"on": {"type": "boolean"}}, ["on"], permission="sensitive")
def wifi(on: bool) -> dict:
    ok, out = _nm("radio", "wifi", "on" if on else "off")
    _, now = _nm("radio", "wifi")
    good = ok and (now == "enabled") == bool(on)
    return {"ok": good, "verified": good, **({} if good else {"error": out[:200] or "Wi-Fi did not change"})}
