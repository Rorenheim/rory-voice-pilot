"""Skill registry: every action Rory can take, with the one line the intent model sees.

A skill is registered with @skill("name", "help line ...") on a function run(ctx) that
returns (ok, message). The intent prompt and its action list are built from here, so the
prompt and the dispatcher can never drift apart.
"""

from dataclasses import dataclass, field


@dataclass
class Skill:
    name: str
    help: str
    run: object
    speak: bool = False           # read the result aloud (answers)
    stage: str = "acting"         # progress stage while it runs
    in_prompt: bool = True        # offered to the intent model


@dataclass
class Context:
    """What a skill gets: the words, the parsed fields, and the task's token and progress."""
    text: str
    intent: dict
    token: object
    progress: object
    trace: dict = field(default_factory=dict)

    def field(self, *names: str) -> str:
        for name in names:
            value = str(self.intent.get(name) or "").strip()
            if value:
                return value
        return ""


SKILLS: dict[str, Skill] = {}


def skill(name: str, help: str, speak: bool = False, stage: str = "acting", in_prompt: bool = True):
    def register(fn):
        SKILLS[name] = Skill(name, help, fn, speak=speak, stage=stage, in_prompt=in_prompt)
        return fn
    return register


def get(name: str) -> Skill | None:
    _load()
    return SKILLS.get(name)


def names() -> list[str]:
    _load()
    return [s.name for s in SKILLS.values() if s.in_prompt]


def prompt_lines() -> str:
    _load()
    return "\n".join(f"- {s.name}: {s.help}" for s in SKILLS.values() if s.in_prompt)


_loaded = False


def _load() -> None:
    global _loaded
    if not _loaded:
        _loaded = True
        from voicepilot.skills import catalog  # noqa: F401  (registers every skill)
