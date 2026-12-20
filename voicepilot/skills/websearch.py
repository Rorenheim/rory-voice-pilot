"""Public HTML search: Bing first, DuckDuckGo as fallback. No API key."""

from __future__ import annotations

import base64
import gzip
import html
import logging
import re
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from voicepilot.core.tasks import abandonable

log = logging.getLogger("voicepilot")

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
_CAPTCHA = (
    "/turing/captcha", "b_captcha", "verify you are a human", "verify you are human",
    "bots use duckduckgo", "anomaly-modal", "unusual traffic", "g-recaptcha",
    "cf-challenge", "challenge-form",
)


def _get(url: str, timeout: float = 12.0) -> str:
    return abandonable(_fetch, url, timeout)


def _fetch(url: str, timeout: float) -> str:
    request = urllib.request.Request(url, headers={
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.8",
        "Accept-Encoding": "gzip",
    })
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read(2_000_000)
        if response.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
        charset = response.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, errors="replace")


def _clean(text: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


def _captcha(page: str) -> bool:
    hay = (page or "").lower()
    return any(marker in hay for marker in _CAPTCHA)


def _parse_bing(page: str) -> list[dict]:
    results = []
    for block in re.findall(r'<li class="b_algo"(.*?)</li>', page, re.S):
        match = re.search(r'<h2[^>]*>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.S)
        if not match:
            continue
        href, title = html.unescape(match.group(1)), match.group(2)
        if "bing.com/ck/a" in href:
            packed = urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("u", [""])[0]
            if not packed.startswith("a1"):
                continue
            try:
                href = base64.urlsafe_b64decode(packed[2:] + "=" * (-len(packed[2:]) % 4)).decode()
            except Exception:
                continue
        snippet = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        if href.startswith("http"):
            results.append({
                "url": href,
                "title": _clean(title),
                "snippet": _clean(snippet.group(1) if snippet else ""),
            })
    return results


def _parse_startpage(page: str) -> list[dict]:
    page = re.sub(r"<style[^>]*>.*?</style>", "", page, flags=re.S)
    results = []
    for match in re.finditer(
        r'<a class="result-title result-link[^"]*" href="([^"]+)"[^>]*>(.*?)</a>(.*?)'
        r'(?:<p class="description[^"]*">(.*?)</p>|(?=<a class="result-title))',
        page, re.S,
    ):
        href, title, _, snippet = match.groups()
        href = html.unescape(href)
        title = _clean(title)
        if href.startswith("http") and title and not title.startswith("."):
            results.append({"url": href, "title": title, "snippet": _clean(snippet)})
    return results


def _parse_ddg(page: str) -> list[dict]:
    results = []
    for match in re.finditer(
        r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)'
        r'(?:<a[^>]+class="result__snippet"[^>]*>(.*?)</a>|</div>)',
        page, re.S,
    ):
        href, title, _, snippet = match.groups()
        href = html.unescape(href)
        if "uddg=" in href:
            href = urllib.parse.unquote(
                urllib.parse.parse_qs(urllib.parse.urlparse(href).query).get("uddg", [href])[0]
            )
        if href.startswith("http") and "duckduckgo.com/y.js" not in href:
            results.append({"url": href, "title": _clean(title), "snippet": _clean(snippet)})
    return results


_STOP = {
    "what", "who", "when", "where", "why", "how", "the", "and", "for", "this", "that",
    "with", "from", "about", "many", "much", "people", "live", "lives", "does", "did",
    "tell", "please", "answer", "whats", "which", "whose",
}


def _tokens(query: str) -> set[str]:
    return {word for word in re.findall(r"[a-z0-9]+", query.lower()) if len(word) > 2 and word not in _STOP}


def _relevant(query: str, hits: list[dict]) -> list[dict]:
    words = _tokens(query)
    if not words:
        return hits
    distinctive = {word for word in words if len(word) >= 6} or words
    kept = []
    for hit in hits:
        hay = f"{hit.get('title', '')} {hit.get('snippet', '')} {hit.get('url', '')}".lower()
        if any(word in hay for word in distinctive):
            kept.append(hit)
    return kept


def search(query: str, limit: int = 6) -> list[dict]:
    """[{url, title, snippet}]. Empty if every engine failed or asked for a captcha."""
    query = (query or "").strip()
    if not query:
        return []
    engines = (
        ("Bing", "https://www.bing.com/search?" + urllib.parse.urlencode({"q": query, "setlang": "en", "cc": "US", "mkt": "en-US"}), _parse_bing),
        ("DuckDuckGo", "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query, "kl": "us-en"}), _parse_ddg),
        ("Startpage", "https://www.startpage.com/do/search?" + urllib.parse.urlencode({"q": query}), _parse_startpage),
    )
    found: list[dict] = []
    seen: set[str] = set()
    for name, url, parse in engines:
        try:
            page = _get(url)
        except Exception:
            log.exception("%s search failed", name)
            continue
        hits = _relevant(query, parse(page))
        if not hits and _captcha(page):
            log.info("%s asked for a captcha; skipping", name)
            continue
        for hit in hits:
            key = hit["url"].split("#")[0].rstrip("/")
            if key in seen:
                continue
            seen.add(key)
            found.append(hit)
            if len(found) >= limit:
                return found
        if found:
            return found
    return found


class _PageText(HTMLParser):
    SKIP = {"script", "style", "nav", "footer", "header", "aside", "noscript",
            "svg", "form", "iframe", "button", "select"}
    BLOCK = {"p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6",
             "section", "article", "table", "ul", "ol"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skipstack: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skipstack.append(tag)
        elif not self.skipstack and tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            while self.skipstack and self.skipstack.pop() != tag:
                pass
        elif not self.skipstack and tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skipstack:
            self.out.append(data)


def _html_to_text(raw: str, limit: int) -> str:
    match = re.search(r"<(main|article)[^>]*>(.*)</\1>", raw, re.S | re.I)
    if match and len(match.group(2)) > 400:
        raw = match.group(2)
    parser = _PageText()
    try:
        parser.feed(raw)
    except Exception:
        return ""
    lines = [re.sub(r"\s+", " ", line).strip() for line in "".join(parser.out).splitlines()]
    text = " ".join(line for line in lines if line)
    return text[:limit]


def page_text(url: str, limit: int = 2500) -> str:
    """Readable text from one result page, or empty on failure."""
    try:
        page = _get(url, timeout=10)
    except Exception:
        return ""
    if _captcha(page):
        return ""
    return _html_to_text(page, limit)


def fetch_context(hits: list[dict], pages: int = 3, limit: int = 2200) -> str:
    """Open the top result pages and collect their text."""
    chunks = []
    for hit in hits[:pages]:
        url = hit.get("url") or ""
        title = hit.get("title") or url
        text = page_text(url, limit=limit)
        if len(text) < 80:
            text = (hit.get("snippet") or "").strip()
        if text:
            chunks.append(f"{title}\n{text[:limit]}")
    return "\n\n".join(chunks)
