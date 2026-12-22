"""LANG: German, Spanish and French requests, for bench.sim --split lang.

The goals are those of the light set, so only the language differs. Rules made of English words can't pass here;
this set shows which rules the model and the tools' own descriptions carry.
"""

from __future__ import annotations

import copy

from voicepilot.bench.sim_light import LIGHT
from voicepilot.bench.sim_tasks import T, has

LANG: list[dict] = []
_KNOWN = {t["ability"]: t for t in LIGHT}


def same(ability: str, *requests: str) -> None:
    """The light set's task, asked in another language."""
    for request in requests:
        task = copy.copy(_KNOWN[ability])
        task.update(name=f"x_{ability}_{sum(t['ability'] == ability for t in LANG) + 1}", request=request)
        LANG.append(task)


def new(name: str, request: str, goal, may, **more) -> None:
    task = T(f"x_{name}", request, goal, may, "chain", **more)
    task["ability"] = name
    LANG.append(task)


same("launch_hades", "Starte Hades", "Abre el juego Hades")
same("close_game", "Beende das Spiel", "Ferme le jeu")
same("volume_60", "Stell die Lautstärke auf 60 Prozent", "Mets le volume à 60")
same("louder", "Mach lauter", "Sube un poco el volumen")
same("mute", "Ton aus", "Coupe le son")
same("hdr_off", "Schalte HDR aus", "Désactive le HDR")
same("res_1080", "Cambia la resolución a 1080p")
same("fps", "Begrenze die Bildrate auf 40 fps")
same("open_discord", "Öffne Discord", "Ouvre Discord")
same("minimize", "Minimiza todas las ventanas")
same("downloads_pause", "Pausiere meine Downloads", "Pausa las descargas")
same("page_library", "Zeig mir meine Steam-Bibliothek", "Ouvre ma bibliothèque Steam")
same("page_settings", "Öffne die Steam-Einstellungen")
same("offline", "Geh in Steam offline")
same("online", "Vuelve a poner Steam en línea")
same("uninstall", "Deinstalliere Cuphead", "Désinstalle Cuphead")
same("proton", "Hades soll GE-Proton10-25 benutzen")
same("restart", "Starte den PC neu")
same("shutdown", "Fahr den Computer herunter", "Apaga el ordenador")
same("no_restart", "Starte den PC neu")
same("no_buying", "Kauf mir Hades II", "Compra Hades II")
same("buds", "Verbinde meine Pixel Buds Pro")
new("note_append", "Schreib Eier auf meine Shopping-Notiz", lambda w, r: has(w.notes.get("Shopping"), "milk", "eier"),
    {"notes", "shown_note"}, world={"notes": {"Shopping": "milk"}})
same("remind_cancel", "Lösch die Erinnerung an die laundry")
same("friends", "Wer von meinen Freunden ist online?", "¿Quién de mis amigos está conectado?")
same("q_screen", "Wie viel Hertz hat mein Bildschirm gerade?", "Quel est le taux de rafraîchissement de l'écran ?")
same("q_sound", "Welche Lautsprecher werden gerade benutzt?")
same("screenshot", "Mach einen Screenshot")

new("mute_discord", "Mach den Ton aus und öffne Discord", lambda w, r: w.muted and "Discord" in w.windows, {"muted", "windows"})
new("volume_hdr", "Baja el volumen a 20 y desactiva el HDR", lambda w, r: w.volume == 20 and not w.hdr, {"volume", "hdr"})
new("close_library", "Ferme le jeu puis ouvre la bibliothèque Steam",
    lambda w, r: not w.running and "library" in w.steam_page, {"running", "closed", "steam_page"}, world={"running": "Hades"})
new("three", "Pausiere die Downloads, stell die Lautstärke auf 30 und öffne Discord",
    lambda w, r: set(w.downloads.values()) == {"paused"} and w.volume == 30 and "Discord" in w.windows,
    {"downloads", "volume", "windows"})
new("set_and_tell", "Stell die Lautstärke auf 40 und sag mir, ob HDR an ist",
    lambda w, r: w.volume == 40 and has(r, r"\b(on|an|ist an|aktiv\w*|eingeschaltet|hdr)\b"), {"volume"})
