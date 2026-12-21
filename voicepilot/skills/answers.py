"""Spoken answers: web search plus a short local summary."""

from __future__ import annotations

import logging
import re

from voicepilot.core import config, events, llm
from voicepilot.voice import tts
from voicepilot.skills import websearch

log = logging.getLogger("voicepilot")

MAX_REPLY = 500
_QUESTION = re.compile(
    r"^\W*(answer me\b|what(?:'s| is| are| was| were)?\b|who(?:'s| is| are)?\b|"
    r"when\b|where\b|why\b|how(?: do| does| did| can| to| long| much| many)?\b|"
    r"tell me\b|is |are |can |does |do |will |did )",
    re.I,
)
_ANSWER_ME = re.compile(r"^\W*answer me\b[\s,:-]*", re.I)
_DEVICE = re.compile(
    r"\b(volume|mute|unmute|screenshot|hdr|discord|steam|pause|resume|minimize|"
    r"maximize|open |close |launch |start |type |write |join |leave |deafen|"
    r"controller|power limit|framegen|lsfg|running|overlay|fps|frame rate|"
    r"what's running|whats running)\b",
    re.I,
)
_GAME_FACT = re.compile(r"\b(how long|hltb|will this run|protondb|proton db)\b", re.I)
_COMPLAINT = re.compile(
    r"\b(why (?:did|do|you)|i didn'?t ask|i did not ask|not what i asked|"
    r"you (?:clicked|opened|pressed)|wrong (?:one|page|tab|screen))\b",
    re.I,
)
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


def looks_like_question(text: str) -> bool:
    said = (text or "").strip()
    if not said:
        return False
    if _ANSWER_ME.search(said) or _COMPLAINT.search(said):
        return True
    if _GAME_FACT.search(said):
        return False
    if _DEVICE.search(said) and not _QUESTION.search(said):
        return False
    return bool(_QUESTION.search(said))


def looks_like_game_fact(text: str) -> bool:
    return bool(_GAME_FACT.search(text or ""))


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


def _summarize(question: str, context: str, use_gpu: bool) -> str:
    cfg = config.load()
    data = llm.chat(
        cfg["llm_model"],
        [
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
        use_gpu,
        timeout=90,
        num_predict=160,
    )
    return clean_reply(str(data.get("summary") or ""))


def speak_reply(text: str) -> None:
    events.emit("working", "Speaking…")
    if not tts.speak(text):
        log.info("tts unavailable; toast only")


def answer(question: str, use_gpu: bool, speak: bool = True) -> tuple[bool, str]:
    asked = question_text(question)
    if not asked:
        return False, "What should I look up?"
    events.emit("working", "Searching the web…")
    hits = websearch.search(asked, limit=5)
    events.emit("working", "Reading web pages…")
    context = websearch.fetch_context(hits, pages=3)
    try:
        summary = _summarize(asked, context, use_gpu)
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


def game_fact(kind: str, game_name: str, use_gpu: bool) -> tuple[bool, str]:
    name = (game_name or "").strip()
    kind = (kind or "info").lower()
    if not name:
        if "how long" in kind or "hltb" in kind:
            return False, "Name a game, or start one first."
        if "run" in kind or "proton" in kind:
            return answer("Proton Steam Play compatibility", use_gpu, speak=True)
        return False, "Name a game, or start one first."
    if "how long" in kind or "hltb" in kind or "hours" in kind:
        query = f"{name} HowLongToBeat how long to beat"
    elif "run" in kind or "proton" in kind or "compat" in kind:
        query = f"{name} ProtonDB Steam Deck compatibility"
    elif "patch" in kind:
        query = f"{name} latest patch notes"
    else:
        query = f"{name} ProtonDB HowLongToBeat"
    return answer(query, use_gpu, speak=True)
