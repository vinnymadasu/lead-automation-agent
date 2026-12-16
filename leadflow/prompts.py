"""Versioned prompt pack loader. Prompts live in /prompts/<id>.md with a front-matter header."""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache

from .config import ROOT
from .schemas import Qualification

PROMPT_DIR = ROOT / "prompts"


@dataclass(frozen=True)
class PromptTemplate:
    id: str
    system: str
    user: str


@lru_cache(maxsize=None)
def load_prompt(prompt_id: str) -> PromptTemplate:
    path = PROMPT_DIR / f"{prompt_id}.md"
    text = path.read_text(encoding="utf-8")
    if text.startswith("---"):
        text = text.split("---", 2)[2]
    _, _, rest = text.partition("## system")
    system, _, user = rest.partition("## user")
    return PromptTemplate(prompt_id, system.strip(), user.strip())


def _strip(node):
    """Drop titles, descriptions and defaults: the prompt defines each field in words, so they only cost tokens."""
    if isinstance(node, dict):
        return {k: _strip(v) for k, v in node.items() if k not in ("title", "description", "default")}
    if isinstance(node, list):
        return [_strip(v) for v in node]
    return node


def compact_schema() -> str:
    return json.dumps(_strip(Qualification.model_json_schema()), separators=(",", ":"))


def render(prompt_id: str, *, lead_text: str, today: str, business_name: str, usd_to_inr: float) -> tuple[str, str]:
    tpl = load_prompt(prompt_id)
    values = {
        "{{schema}}": compact_schema(),
        "{{today}}": today,
        "{{business_name}}": business_name,
        "{{usd_to_inr}}": f"{usd_to_inr:g}",
    }
    system, user = tpl.system, tpl.user
    for key, value in values.items():
        system = system.replace(key, value)
        user = user.replace(key, value)
    # The lead goes in last, so nothing inside it can be mistaken for a template placeholder.
    user = user.replace("{{lead}}", lead_text)
    return system, user
