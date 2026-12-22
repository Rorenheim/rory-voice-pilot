"""Spoken answers: web search plus a short local summary."""

from __future__ import annotations

import logging
import re

from voicepilot.core import config, events, llm
from voicepilot.skills import websearch

log = logging.getLogger("voicepilot")

MAX_REPLY = 500
_ANSWER_ME = re.compile(r"^\W*answer me\b[\s,:-]*", re.I)
_THINK = re.compile(r"<think>.*?</think>", re.S | re.I)
_REASONING = re.compile(
    r"\b(the user is asking|i need to|let me (review|check|think)|the notes provided|"
    r"none of (these|the) notes|i should|based on the (provided )?notes|"
    r"the web pages|provided notes|in the notes|the provided text|appears to be|"
    r"i couldn't find a reliable answer based|keep my response)\b",
    re.I,
)

SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
}


def question_text(text: str) -> str:
    asked = _ANSWER_ME.sub("", text or "").strip(" \t.:;,-")
    return asked or (text or "").strip()


def limit_reply(text: str, limit: int = MAX_REPLY) -> str:
    said = " ".join((text or "").split())
    if len(said) <= limit:
        return said
    cut = said[:limit].rsplit(" ", 1)[0].rstrip(" ,;:")
    return (cut or said[:limit]).rstrip() + "…"


def clean_reply(text: str) -> str:
    said = _THINK.sub("", text or "")
    said = re.sub(r"</?think>", "", said, flags=re.I)
    said = " ".join(said.split())
    if _REASONING.search(said):
        sentences = re.split(r"(?<=[.!?])\s+", said)
        kept = [part for part in sentences if part and not _REASONING.search(part)]
        said = " ".join(kept).strip()
    if not said or _REASONING.search(said):
        return ""
    return limit_reply(said)


def _summarize(question: str, context: str) -> str:
    cfg = config.load()
    data = llm.json_call([
            {"role": "system", "content":
             "Answer the question from the web pages. Return JSON {\"summary\": \"...\"}. "
             "summary is the answer itself, read aloud to the user: one short sentence, "
             "under 160 characters, with rounded numbers. "
             "Example: {\"summary\": \"The Eiffel Tower is about 330 meters tall.\"} for "
             "'how tall is the eiffel tower'. "
             "If the pages do not contain the answer: {\"summary\": \"I could not find a reliable answer.\"}"},
            {"role": "user", "content": f"Question: {question}\n\nWeb pages:\n{(context or '(none)')[:3500]}"},
        ],
        SUMMARY_SCHEMA,
        timeout=90,
        num_predict=160, role="quick",
    )
    return clean_reply(str(data.get("summary") or ""))


def answer(question: str, speak: bool = True) -> tuple[bool, str]:
    asked = question_text(question)
    if not asked:
        return False, "What should I look up?"
    events.emit("working", "Searching the web…")
    hits = websearch.search(asked, limit=5)
    events.emit("working", "Reading web pages…")
    context = websearch.fetch_context(hits, pages=3)
    try:
        summary = _summarize(asked, context)
    except Exception:
        log.exception("answer summary failed")
        summary = ""
    if not summary:
        summary = clean_reply(context[:500]) if context else ""
        summary = summary or "I could not find a reliable answer."
    summary = limit_reply(summary)
    if speak:
        log.debug("answer ready to speak: %s", summary[:80])
    return True, summary


def game_fact(kind: str, game_name: str) -> tuple[bool, str]:
    name = (game_name or "").strip()
    kind = (kind or "info").lower()
    if not name:
        if "how long" in kind or "hltb" in kind:
            return False, "Name a game, or start one first."
        if "run" in kind or "proton" in kind:
            return answer("Proton Steam Play compatibility", speak=True)
        return False, "Name a game, or start one first."
    if "how long" in kind or "hltb" in kind or "hours" in kind:
        query = f"{name} HowLongToBeat how long to beat"
    elif "run" in kind or "proton" in kind or "compat" in kind:
        query = f"{name} ProtonDB Steam Deck compatibility"
    elif "patch" in kind:
        query = f"{name} latest patch notes"
    else:
        query = f"{name} ProtonDB HowLongToBeat"
    return answer(query, speak=True)
