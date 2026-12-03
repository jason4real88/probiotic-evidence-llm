"""Source assembly, quote verification, and turning extractions into analysable outcomes."""
from __future__ import annotations

import math
import re
import sqlite3
from dataclasses import dataclass

from .schemas import Arm, StudyExtraction

# ------------------------------------------------------------------ sources


def study_sources(con: sqlite3.Connection, status: str = "included") -> list[dict]:
    """One source document per gold study: PubMed record + PMC full text when available.

    A study can have several reports; prefer the one with open full text, else the first.
    """
    rows = con.execute(
        """SELECT g.study_id, r.pmid, r.title, r.abstract, r.pub_types, r.year, f.body
           FROM gold g JOIN records r ON r.pmid = g.pmid
           LEFT JOIN fulltext f ON f.pmid = r.pmid
           WHERE g.status = ? ORDER BY g.study_id, (f.body IS NULL), r.pmid""",
        (status,),
    ).fetchall()
    seen, out = set(), []
    for r in rows:
        if r["study_id"] in seen:
            continue
        seen.add(r["study_id"])
        text = f"Title: {r['title']}\nPublication type: {r['pub_types']}\nYear: {r['year']}\n" \
               f"Abstract: {r['abstract'] or '(no abstract available)'}"
        if r["body"]:
            text += "\n\nFull text (open access):\n" + r["body"]
        out.append({"study_id": r["study_id"], "pmid": r["pmid"], "text": text,
                    "source": "fulltext" if r["body"] else "abstract"})
    return out


# ------------------------------------------------------------------ verification

_DASHES = dict.fromkeys(map(ord, "‐‑‒–—−"), "-")
_NUM = re.compile(r"(?<![\d.])\d+(?:[.,·]\d+)?")


def norm(s: str) -> str:
    s = s.translate(_DASHES).replace(" ", " ").replace(" | ", " ")
    return re.sub(r"\s+", " ", s).strip().lower()


def quote_found(quote: str, source_norm: str) -> bool:
    q = norm(quote).strip(" .\"'")
    return len(q) >= 8 and q in source_norm


def numbers_in(text: str) -> set[float]:
    """Every number a reader could take from the text.

    A comma is ambiguous ("[37,111]" is a list, "3,5 days" a decimal, "1,200" a thousands
    separator), so all readings are kept: this is a presence check, not a parser.
    """
    out = set()
    for m in _NUM.finditer(text):
        s = m.group(0).replace("·", ".")
        variants = [s]
        if "," in s:
            a, b = s.split(",")
            variants += [f"{a}.{b}", a, b, a + b]
        for v in variants:
            try:
                out.add(round(float(v), 4))
            except ValueError:
                pass
    return out


ARM_NUMBER_FIELDS = ("n_randomized", "d48_events", "d48_total", "dur_center", "dur_dispersion",
                     "dur_low", "dur_high", "dur_n")


@dataclass
class ArmCheck:
    quotes_total: int
    quotes_found: int
    unsupported: list[str]           # numeric fields whose value is not in any verified quote

    @property
    def ok(self) -> bool:
        return not self.unsupported


def check_arm(arm: Arm, source_norm: str) -> ArmCheck:
    good = [q for q in arm.quotes if quote_found(q, source_norm)]
    nums = set().union(*(numbers_in(q) for q in good)) if good else set()
    unsupported = [
        f for f in ARM_NUMBER_FIELDS
        if getattr(arm, f) is not None and round(float(getattr(arm, f)), 4) not in nums
    ]
    return ArmCheck(len(arm.quotes), len(good), unsupported)


# ------------------------------------------------------------------ outcome derivation


def to_mean_sd(arm: Arm) -> tuple[float, float, int, bool] | None:
    """Duration in hours as (mean, sd, n, approximated). Follows the Cochrane Handbook 6.5.2."""
    n = arm.dur_n or arm.n_randomized
    if arm.dur_center is None or not n or arm.dur_unit == "not_reported":
        return None
    k = 24.0 if arm.dur_unit == "days" else 1.0
    c, d, lo, hi = arm.dur_center, arm.dur_dispersion, arm.dur_low, arm.dur_high
    t = arm.dur_dispersion_type
    if arm.dur_center_type == "mean":
        if t == "sd" and d is not None:
            return c * k, d * k, n, False
        if t == "se" and d is not None:
            return c * k, d * math.sqrt(n) * k, n, False
        if t == "ci95" and lo is not None and hi is not None:
            return c * k, math.sqrt(n) * (hi - lo) / 3.92 * k, n, False
    if arm.dur_center_type == "median":
        if t == "iqr" and lo is not None and hi is not None:      # Wan et al. 2014
            return (lo + c + hi) / 3 * k, (hi - lo) / 1.35 * k, n, True
        if t == "range" and lo is not None and hi is not None:    # Hozo et al. 2005
            return (lo + 2 * c + hi) / 4 * k, (hi - lo) / 4 * k, n, True
    return None


def combine_groups(groups: list[tuple[float, float, int]]) -> tuple[float, float, int]:
    """Pool several arms into one (Cochrane Handbook Table 6.5.a)."""
    m, s, n = groups[0]
    for m2, s2, n2 in groups[1:]:
        N = n + n2
        mean = (n * m + n2 * m2) / N
        var = ((n - 1) * s**2 + (n2 - 1) * s2**2 + n * n2 / N * (m - m2) ** 2) / (N - 1)
        m, s, n = mean, math.sqrt(var), N
    return m, s, n


def study_outcomes(study_id: str, ex: StudyExtraction, source_text: str) -> dict:
    """Study-level binary and continuous rows, with a verification flag for each."""
    src = norm(source_text)
    checks = {a.label: check_arm(a, src) for a in ex.arms}
    pro = [a for a in ex.arms if a.role == "probiotic"]
    ctl = [a for a in ex.arms if a.role == "control"]
    out: dict = {"study_id": study_id, "binary": None, "continuous": None, "checks": checks}
    if not pro or not ctl:
        return out

    def ok(arms, fields):
        return all(f not in checks[a.label].unsupported for a in arms for f in fields)

    if all(a.d48_events is not None and a.d48_total for a in pro + ctl):
        out["binary"] = {
            "study_id": study_id,
            "ev_pro": sum(a.d48_events for a in pro), "n_pro": sum(a.d48_total for a in pro),
            "ev_ctl": sum(a.d48_events for a in ctl), "n_ctl": sum(a.d48_total for a in ctl),
            "verified": ok(pro + ctl, ("d48_events", "d48_total")),
        }
    conv_p = [to_mean_sd(a) for a in pro]
    conv_c = [to_mean_sd(a) for a in ctl]
    if conv_p and conv_c and None not in conv_p and None not in conv_c:
        mp, sp, np_ = combine_groups([x[:3] for x in conv_p])
        mc, sc, nc = combine_groups([x[:3] for x in conv_c])
        dur_fields = ("dur_center", "dur_dispersion", "dur_low", "dur_high")
        out["continuous"] = {
            "study_id": study_id, "m_pro": mp, "sd_pro": sp, "n_pro": np_,
            "m_ctl": mc, "sd_ctl": sc, "n_ctl": nc,
            "approximated": any(x[3] for x in conv_p + conv_c),
            "verified": ok(pro + ctl, dur_fields),
        }
    return out
