"""CVSS v3.x base score from a vector string (FIRST specification), and severity bands."""
from __future__ import annotations

import math

AV = {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}
AC = {"L": 0.77, "H": 0.44}
PR_U = {"N": 0.85, "L": 0.62, "H": 0.27}
PR_C = {"N": 0.85, "L": 0.68, "H": 0.5}
UI = {"N": 0.85, "R": 0.62}
CIA = {"H": 0.56, "L": 0.22, "N": 0.0}


def _roundup(x: float) -> float:
    i = round(x * 100000)
    return i / 100000.0 if i % 10000 == 0 else (math.floor(i / 10000) + 1) / 10.0


def cvss3_score(vector: str) -> float | None:
    if not vector or not vector.startswith("CVSS:3"):
        return None
    try:
        m = dict(p.split(":", 1) for p in vector.split("/")[1:])
        changed = m["S"] == "C"
        iss = 1 - (1 - CIA[m["C"]]) * (1 - CIA[m["I"]]) * (1 - CIA[m["A"]])
        impact = 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15 if changed else 6.42 * iss
        expl = 8.22 * AV[m["AV"]] * AC[m["AC"]] * (PR_C if changed else PR_U)[m["PR"]] * UI[m["UI"]]
    except (KeyError, ValueError):
        return None
    if impact <= 0:
        return 0.0
    return _roundup(min(1.08 * (impact + expl), 10)) if changed else _roundup(min(impact + expl, 10))


def band(score: float | None) -> str:
    if score is None:
        return "unknown"
    if score >= 9.0:
        return "critical"
    if score >= 7.0:
        return "high"
    if score >= 4.0:
        return "medium"
    if score > 0:
        return "low"
    return "unknown"


WORDS = {
    "critical": "critical", "urgent": "critical",
    "high": "high", "important": "high",
    "medium": "medium", "moderate": "medium",
    "low": "low", "negligible": "low", "unimportant": "low",
}
ORDER = {"critical": 4, "high": 3, "medium": 2, "low": 1, "unknown": 0}


def normalize(word: str | None) -> str | None:
    """Vendor wording (Ubuntu priority, Debian urgency, Red Hat / Microsoft severity) -> our five bands."""
    if not word:
        return None
    w = str(word).strip().lower().split("/")[0].strip()
    w = w.replace("*", "").strip()
    return WORDS.get(w)


def worst(*levels: str | None) -> str:
    return max((x or "unknown" for x in levels), key=lambda x: ORDER.get(x, 0), default="unknown")
