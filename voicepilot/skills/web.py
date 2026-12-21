"""Open the browser or a website by name ("open LinkedIn", "go to youtube.com", "search the web for ...")."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import time
import urllib.parse

from voicepilot.control import session
from voicepilot.router.registry import Context, skill

SITES = {
    "linkedin": "https://www.linkedin.com/", "linked in": "https://www.linkedin.com/",
    "youtube": "https://www.youtube.com/", "you tube": "https://www.youtube.com/",
    "twitch": "https://www.twitch.tv/", "reddit": "https://www.reddit.com/", "github": "https://github.com/",
    "gmail": "https://mail.google.com/", "google mail": "https://mail.google.com/", "email": "https://mail.google.com/",
    "google": "https://www.google.com/", "google drive": "https://drive.google.com/",
    "google docs": "https://docs.google.com/", "calendar": "https://calendar.google.com/",
    "maps": "https://maps.google.com/", "google maps": "https://maps.google.com/",
    "twitter": "https://x.com/", "x": "https://x.com/", "facebook": "https://www.facebook.com/",
    "instagram": "https://www.instagram.com/", "netflix": "https://www.netflix.com/",
    "amazon": "https://www.amazon.com/", "wikipedia": "https://en.wikipedia.org/",
    "chatgpt": "https://chatgpt.com/", "chat gpt": "https://chatgpt.com/", "claude": "https://claude.ai/",
    "protondb": "https://www.protondb.com/", "proton db": "https://www.protondb.com/",
    "steamdb": "https://steamdb.info/", "steam db": "https://steamdb.info/",
    "nexus mods": "https://www.nexusmods.com/", "nexusmods": "https://www.nexusmods.com/",
    "discord web": "https://discord.com/app", "spotify web": "https://open.spotify.com/",
    "whatsapp": "https://web.whatsapp.com/", "telegram web": "https://web.telegram.org/",
    "outlook": "https://outlook.live.com/", "hacker news": "https://news.ycombinator.com/",
}
BROWSER_WORDS = re.compile(r"^(the\s+|my\s+|a\s+|new\s+)*(web\s+)?(browser|internet|chrome|google chrome|firefox)"
                           r"(\s+window|\s+tab)?$", re.I)
_DOMAIN = re.compile(r"\b([a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|tv|gg|dev|ai|app|co|info|me|uk|de|ua))"
                     r"(/\S*)?\b", re.I)
_FILLER = re.compile(r"^(please\s+)?(open|go to|navigate to|visit|show|launch|load|bring up|take me to)\s+"
                     r"(the\s+|my\s+)?|\s+(website|web site|site|page|web page|in (the )?browser|in chrome|"
                     r"in firefox|please|there|in there|in it|on it|for me|now)$", re.I)


def site_name(said: str) -> str:
    name = said.strip(" .!?").lower()
    for _ in range(3):
        name = _FILLER.sub("", name).strip(" .!?")
    return name


def url_for(said: str) -> str | None:
    """A URL for a spoken site name, or None if it doesn't name a site."""
    name = site_name(said)
    if not name:
        return None
    if name in SITES:
        return SITES[name]
    domain = _DOMAIN.search(said)
    if domain:
        found = domain.group(0)
        return found if found.startswith("http") else "https://" + found
    squashed = name.replace(" ", "")
    if squashed in SITES:
        return SITES[squashed]
    return None


_UI_NOUNS = re.compile(r"\b(folder|file|files|settings?|tab|window|menu|page|panel|directory|drive|disk|app|"
                       r"application|program|game|library|downloads|documents|desktop|terminal|control|options?|"
                       r"preferences|properties|dialog)\b", re.I)


def looks_like_site(said: str) -> bool:
    """A known site, a domain, or a short brand-like name that isn't a folder, setting or window."""
    name = site_name(said)
    if not name:
        return False
    if url_for(said):
        return True
    return len(name.split()) <= 2 and not _UI_NOUNS.search(name)


def lucky(name: str) -> str:
    """Let the search engine pick the site: DuckDuckGo's first-result redirect."""
    return "https://duckduckgo.com/?q=" + urllib.parse.quote_plus("\\" + name)


def search_url(query: str) -> str:
    return "https://duckduckgo.com/?q=" + urllib.parse.quote_plus(query)


def _default_browser() -> str:
    try:
        out = subprocess.run(["xdg-settings", "get", "default-web-browser"], capture_output=True, text=True,
                             timeout=3).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        out = ""
    return out.removesuffix(".desktop") or "firefox"


def open_url(url: str) -> bool:
    if session.session() == "gamescope":
        session.popen(["steam", "steam://openurl/" + url])  # Steam's own browser in Game Mode
        return True
    opener = shutil.which("xdg-open") or "/usr/bin/xdg-open"
    if not os.path.exists(opener):
        return False
    session.popen([opener, url])
    time.sleep(0.3)
    return True


def open_browser() -> tuple[bool, str]:
    if session.session() == "gamescope":
        return open_url("https://www.google.com/"), "Opening the browser."
    desktop_id = _default_browser()
    try:
        session.popen(["gtk-launch", desktop_id])
    except OSError:
        return False, "Couldn't start the browser."
    return True, "Opening the browser."


def open_site(said: str) -> tuple[bool, str]:
    name = site_name(said)
    if BROWSER_WORDS.match(name or ""):
        return open_browser()
    url = url_for(said)
    label = name.title() if name else url
    if url is None:
        if not name:
            return open_browser()
        url = lucky(name)
    return (open_url(url), f"Opening {label}.") if url else (False, "No website named.")


# Bare "search for X" is not a web search: it may be Steam library, Steam store, or the page on screen.
SEARCH = re.compile(r"^(?:please\s+)?(?:google|search\s+(?:the\s+web|online|google|the\s+internet)|"
                    r"look\s+up\s+online|find\s+online)\s+(?:for\s+|about\s+)?(?P<query>.+?)[.!?]?$", re.I)
WEB_SEARCH = SEARCH


def web_query(said: str) -> str:
    asked = SEARCH.match((said or "").strip())
    query = (asked.group("query") if asked else "").strip(" .!?")
    if query.lower() in {"", "for", "about", "something", "search"}:
        return ""
    return query


@skill("open_website", 'open a website or the web browser, or search the web. "target" = the site as said '
       '(LinkedIn, YouTube, reddit.com, "browser" for just the browser). "text" = the search query only when '
       'the user asked to google or search the web/online. Steam library or store search is steam_search.')
def open_website(ctx: Context):
    query = web_query(ctx.text)
    if not query and ctx.field("text") and SEARCH.match(ctx.text.strip()):
        query = ctx.field("text")
    if query:
        return open_url(search_url(query)), f"Searching the web for {query}."
    return open_site(ctx.field("target", "app") or ctx.text)
