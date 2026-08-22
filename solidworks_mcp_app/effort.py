"""
Automatic Effort Selection
--------------------------
Extended thinking is priced in tokens and paid in latency, so spending a
large budget on "how many bodies are there" is waste and spending a small
one on "design a sheet metal enclosure for this board" produces a bad part.
This module reads the request and picks the budget for it.

The classifier is deterministic and local: no model call, no network, no
latency before the first token. It scores the text on signals that actually
predict how much work the request implies - whether it only reads the model
or changes it, how many steps it names, which CAD disciplines it touches,
and how much of the decision it leaves to the agent - and maps the score to
one of five levels.

Both Turkish and English are recognised, because the request is written in
whichever one the user thinks in.

The scoring is intentionally readable rather than clever. When it is wrong,
the fix is to move a phrase between the tables below, and the caller can
always pin a level explicitly instead.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Dict, List, Optional

# Thinking budgets in tokens. The API requires at least 1024 when thinking is
# enabled, and the budget must stay below max_tokens.
EFFORT_BUDGETS: Dict[str, Optional[int]] = {
    "none": None,
    "low": 2048,
    "medium": 8192,
    "high": 16384,
    "max": 32768,
}

EFFORT_ORDER = ["none", "low", "medium", "high", "max"]

# Score thresholds. A request scores from the tables below and lands in the
# highest band it reaches.
LEVEL_THRESHOLDS = [
    (12, "max"),
    (7, "high"),
    (3, "medium"),
    (1, "low"),
    (0, "none"),
]

# Reading the model costs nothing to get wrong: the agent can look again.
READ_ONLY_TERMS = {
    "listele", "goster", "kac", "kacar", "nedir", "ne kadar", "olcusu",
    "durumu", "bilgisi", "raporla", "ozetle", "bul", "hangi",
    "list", "show", "what", "how many", "how much", "which", "report",
    "status", "info", "inspect", "check", "find", "tell me",
}

# Changing the model is where a wrong plan costs a rebuild.
MUTATING_TERMS = {
    "olustur", "yarat", "ciz", "ekle", "kes", "sil", "degistir", "duzenle",
    "uygula", "ayarla", "yeniden adlandir", "tasarla", "modelle", "uret",
    "donustur", "kaydet", "disa aktar", "uzat", "yuvarla", "pahla",
    "delik ac", "kanal ac", "cep ac", "kalinlastir", "aynala",
    "create", "make", "draw", "add", "cut", "delete", "remove", "change",
    "edit", "apply", "set", "rename", "design", "model", "build", "convert",
    "export", "generate", "produce",
}

# Disciplines whose operations carry ordering constraints an agent has to
# reason about rather than execute blindly.
COMPLEX_DOMAIN_TERMS = {
    "montaj": 2, "assembly": 2, "mate": 2, "iliski": 2,
    "sac": 2, "sheet metal": 2, "aciniim": 2, "flat pattern": 2,
    "bukum": 2, "flange": 2, "flans": 2,
    "pafta": 2, "drawing": 2, "teknik resim": 2, "gorunus": 1, "view": 1,
    "imalat paketi": 3, "manufacturing package": 3,
    "pattern": 1, "dizi": 1, "ayna": 1, "mirror": 1,
    "loft": 1, "sweep": 1, "supurme": 1, "revolve": 1, "dondurme": 1,
    "kabuk": 1, "shell": 1, "kalip egimi": 1, "draft": 1,
    "delik": 1, "hole": 1, "kanal": 1, "cep": 1, "pocket": 1,
    "denklem": 1, "equation": 1, "konfigurasyon": 2, "configuration": 2,
    "tolerans": 1, "tolerance": 1, "kutle": 1, "mass": 1,
    "optimize": 3, "optimizasyon": 3, "hesapla": 2, "calculate": 2,
    "analiz": 2, "analysis": 2, "girisim": 2, "interference": 2,
}

# Phrases that hand the decision to the agent rather than describing it.
OPEN_ENDED_TERMS = {
    "sence", "onerir", "oner", "en iyi", "uygun", "karar ver", "nasil olmali",
    "tasarla", "iyilestir", "gelistir", "duzelt", "sorun", "neden",
    "suggest", "recommend", "best", "appropriate", "decide", "should i",
    "improve", "optimise", "optimize", "fix", "why", "figure out",
    "work out", "come up with",
}

# Phrases that mark a request as a sequence rather than a single action.
MULTI_STEP_TERMS = {
    "sonra", "ardindan", "once", "daha sonra", "ve sonra", "her biri",
    "hepsi", "tum", "butun", "toplu", "sirayla",
    "then", "after that", "first", "next", "finally", "each", "all",
    "every", "batch", "for every", "one by one",
}

# A request that names a file or a path is usually a real job, not a probe.
PATH_PATTERN = re.compile(r"[a-zA-Z]:[\\/]|\.sld(prt|asm|drw)\b|\.(step|stp|dxf|dwg|pdf|stl)\b",
                          re.IGNORECASE)
NUMBERED_STEP_PATTERN = re.compile(r"(^|\n)\s*(\d+[.)]|[-*•])\s+")
DIMENSION_PATTERN = re.compile(r"\b\d+([.,]\d+)?\s*(mm|cm|m|in|inch|deg|°)\b",
                               re.IGNORECASE)


@dataclass
class EffortDecision:
    """The chosen level, the budget it maps to, and why it was chosen."""

    level: str
    budget_tokens: Optional[int]
    score: int
    reasons: List[str] = field(default_factory=list)
    automatic: bool = True

    def as_dict(self) -> Dict:
        return {
            "level": self.level,
            "budget_tokens": self.budget_tokens,
            "score": self.score,
            "reasons": self.reasons,
            "automatic": self.automatic,
        }


def _fold(text: str) -> str:
    """
    Lowercase and strip accents, so Turkish input matches the term tables.

    'Çiz' and 'ciz' are the same instruction; the tables are written without
    diacritics so one spelling of each term is enough.
    """
    lowered = (text or "").casefold()
    # Turkish dotless i survives casefold but not the comparison, so it is
    # normalised explicitly before the accents are stripped.
    lowered = lowered.replace("ı", "i").replace("İ", "i")
    decomposed = unicodedata.normalize("NFKD", lowered)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _compile(terms) -> Dict[str, "re.Pattern"]:
    """
    Match each term at the start of a word, suffixes allowed.

    Turkish glues its endings on, so 'olustur' has to match 'olusturur' and
    'olusturabilir misin'. A plain substring search would do that but would
    also find 'kes' inside 'yukseklik', so the match is anchored to a word
    boundary on the left only.
    """
    return {term: re.compile(r"(?<![0-9a-z])" + re.escape(term))
            for term in terms}


_READ_ONLY_PATTERNS = _compile(READ_ONLY_TERMS)
_MUTATING_PATTERNS = _compile(MUTATING_TERMS)
_DOMAIN_PATTERNS = _compile(COMPLEX_DOMAIN_TERMS)
_OPEN_ENDED_PATTERNS = _compile(OPEN_ENDED_TERMS)
_MULTI_STEP_PATTERNS = _compile(MULTI_STEP_TERMS)


def _contains_any(text: str, patterns: Dict[str, "re.Pattern"]) -> List[str]:
    """Every term whose pattern appears in the folded text."""
    return sorted(term for term, pattern in patterns.items()
                  if pattern.search(text))


def classify_effort(prompt: str, history_length: int = 0,
                    last_turn_failed: bool = False) -> EffortDecision:
    """
    Choose a thinking level for one request.

    Args:
        prompt: What the user typed
        history_length: Number of prior turns; a long conversation carries
            state the agent has to hold in mind
        last_turn_failed: Whether the previous turn ended in a tool error,
            which is the clearest signal that the easy path did not work

    Returns:
        An EffortDecision naming the level, its budget and the reasons.
    """
    text = _fold(prompt)
    words = text.split()
    score = 0
    reasons: List[str] = []

    if not words:
        return EffortDecision("none", None, 0, ["empty request"])

    mutating = _contains_any(text, _MUTATING_PATTERNS)
    read_only = _contains_any(text, _READ_ONLY_PATTERNS)
    if mutating:
        score += 2
        reasons.append(f"changes the model ({mutating[0]})")
    elif read_only:
        score -= 1
        reasons.append(f"reads the model ({read_only[0]})")

    domain_hits = [(term, COMPLEX_DOMAIN_TERMS[term])
                   for term in _contains_any(text, _DOMAIN_PATTERNS)]
    if domain_hits:
        domain_score = sum(weight for _, weight in domain_hits)
        score += min(domain_score, 6)
        reasons.append("touches " + ", ".join(term for term, _ in
                                              domain_hits[:3]))

    open_ended = _contains_any(text, _OPEN_ENDED_PATTERNS)
    if open_ended:
        score += 3
        reasons.append(f"leaves the decision open ({open_ended[0]})")

    multi_step = _contains_any(text, _MULTI_STEP_PATTERNS)
    if multi_step:
        score += 2
        reasons.append(f"names several steps ({multi_step[0]})")

    if NUMBERED_STEP_PATTERN.search(prompt or ""):
        score += 2
        reasons.append("written as a numbered list")

    sentences = [s for s in re.split(r"[.!?\n]+", prompt or "") if s.strip()]
    if len(sentences) >= 3:
        score += 1
        reasons.append(f"{len(sentences)} sentences")

    if len(words) >= 60:
        score += 2
        reasons.append(f"{len(words)} words")
    elif len(words) >= 25:
        score += 1
        reasons.append(f"{len(words)} words")

    if PATH_PATTERN.search(prompt or ""):
        score += 1
        reasons.append("names a file")

    if len(DIMENSION_PATTERN.findall(prompt or "")) >= 3:
        score += 1
        reasons.append("carries several dimensions")

    if last_turn_failed:
        score += 3
        reasons.append("the previous turn failed")

    if history_length >= 12:
        score += 1
        reasons.append("long conversation")

    score = max(score, 0)
    level = next(name for threshold, name in LEVEL_THRESHOLDS
                 if score >= threshold)
    return EffortDecision(level, EFFORT_BUDGETS[level], score, reasons)


def resolve_effort(prompt: str, setting: str = "auto",
                   history_length: int = 0,
                   last_turn_failed: bool = False) -> EffortDecision:
    """
    Turn the user's effort setting into a decision.

    'auto' classifies the request; any other value pins that level, so the
    setting is an override rather than a hint.
    """
    choice = (setting or "auto").strip().lower()
    if choice == "auto":
        return classify_effort(prompt, history_length, last_turn_failed)
    if choice not in EFFORT_BUDGETS:
        return classify_effort(prompt, history_length, last_turn_failed)
    return EffortDecision(choice, EFFORT_BUDGETS[choice], 0,
                          ["set manually"], automatic=False)


def thinking_config(decision: EffortDecision) -> Optional[Dict]:
    """The Anthropic thinking parameter for a decision, or None when off."""
    if decision.budget_tokens is None:
        return None
    return {"type": "enabled", "budget_tokens": decision.budget_tokens}
