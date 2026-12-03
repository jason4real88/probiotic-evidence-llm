"""Turn the Cochrane review (JATS XML from PMC) into gold-standard tables.

Only derived facts are written out: study IDs, PubMed/PMC IDs, country, probiotic
organisms, risk-of-bias judgements, exclusion reasons and the pooled results table.
The review itself is CC BY-NC 4.0 and is downloaded at run time, not committed.
"""
from __future__ import annotations

import csv
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from .normalize import genera, organisms_in_text, split_countries

ROB_DOMAINS = {
    "random sequence generation": "rob_sequence",
    "allocation concealment": "rob_allocation",
    "blinding of participants and personnel": "rob_blinding_participants",
    "blinding of outcome assessment": "rob_blinding_outcome",
    "incomplete outcome data": "rob_attrition",
    "selective reporting": "rob_reporting",
    "other bias": "rob_other",
}
ROB_COLUMNS = list(ROB_DOMAINS.values())


def _t(el: ET.Element | None) -> str:
    if el is None:
        return ""
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip()


def _ascii_dash(s: str) -> str:
    return s.replace("‐", "-").replace("‑", "-").replace("−", "-").replace("–", "-")


def study_key(raw_title: str) -> str:
    """'Cetina‐Sauri 1994 {published data only}' -> 'Cetina-Sauri 1994'."""
    return _ascii_dash(re.sub(r"\s*\{.*$", "", raw_title)).strip()


@dataclass
class Study:
    study_id: str
    status: str                      # included | excluded | ongoing
    pmids: list[str] = field(default_factory=list)
    pmcids: list[str] = field(default_factory=list)
    title: str = ""
    year: str = ""
    reason: str = ""                 # exclusion reason (excluded studies)
    country: str = ""
    mortality_stratum: str = ""
    organisms: set[str] = field(default_factory=set)
    rob: dict[str, str] = field(default_factory=dict)


@dataclass
class PooledTarget:
    analysis: str
    title: str
    n_studies: int | None
    n_participants: int | None
    method: str
    estimate: float | None
    ci_low: float | None
    ci_high: float | None


@dataclass
class Review:
    studies: list[Study]
    targets: list[PooledTarget]

    def by_status(self, status: str) -> list[Study]:
        return [s for s in self.studies if s.status == status]


REGIONS = {"europe", "africa", "asia", "south america", "latin america", "north america", "middle east"}
_NOTE_FIELDS = r"(?=Causes? of diarrh|Nutritional status|Hydration status|Source of funding|Funding|$)"

# Interventions the regex cannot read (translated product names).
ORGANISM_OVERRIDES = {
    "Xie 2013": {"Bifidobacterium longum", "Lactobacillus delbrueckii"},  # "long-type Bifidobacterium and Bulgarian Lactobacillus"
}


def parse_location(notes: str) -> tuple[str, str]:
    """'Study location: India (high child and adult mortality)Cause of…' -> ('India', 'high child and adult mortality').

    Multi-site trials that name regions rather than countries come back as 'multinational'.
    """
    m = re.search(r"(?:Study locations?|Location)\s*:\s*(.*?)" + _NOTE_FIELDS, notes)
    if not m:
        return "", ""
    loc = m.group(1)
    strata = re.findall(r"\(([^)]*mortality[^)]*)\)", loc)
    head, _, tail = loc.partition(";")
    if "mortality" in tail and not strata:
        strata = [tail.strip()]
    countries = split_countries(re.sub(r"\([^)]*\)", "", head))
    countries = {c for c in countries if c and not c[0].isdigit()}
    if len(countries) > 2 or any(c.lower() in REGIONS or "site" in c.lower() for c in countries):
        return "multinational", "; ".join(strata)
    return "; ".join(sorted(countries)), "; ".join(strata)


def _study_lists(root: ET.Element) -> list[Study]:
    sections = {
        "References to studies included in this review": "included",
        "References to studies excluded from this review": "excluded",
        "References to ongoing studies": "ongoing",
    }
    studies = []
    for rl in root.iter("ref-list"):
        status = sections.get(_t(rl.find("title")))
        if status is None:
            continue
        for sub in rl.findall("ref-list"):
            st = Study(study_id=study_key(_t(sub.find("title"))), status=status)
            for i, cit in enumerate(sub.iter("mixed-citation")):
                for pid in cit.findall("pub-id"):
                    kind, val = pid.get("pub-id-type"), (pid.text or "").strip()
                    if kind == "pmid" and val not in st.pmids:
                        st.pmids.append(val)
                    elif kind == "pmcid" and val not in st.pmcids:
                        st.pmcids.append(val)
                if i == 0:
                    st.title = _t(cit.find("article-title"))
                    st.year = _t(cit.find("year"))
            studies.append(st)
    return studies


def _characteristics(root: ET.Element, by_id: dict[str, Study]) -> None:
    for sec in root.iter("sec"):
        title = _t(sec.find("title"))
        if title.startswith("Characteristics of included studies"):
            for tw in sec.iter("table-wrap"):
                study = by_id.get(study_key(_t(tw.find("caption"))))
                if study is None:
                    continue
                for tr in tw.iter("tr"):
                    cells = [c for c in tr if c.tag in ("td", "th")]
                    if len(cells) < 2:
                        continue
                    head, body = _t(cells[0]), _t(cells[1])
                    if head == "Interventions":
                        study.organisms = ORGANISM_OVERRIDES.get(study.study_id) or organisms_in_text(body)
                    elif head == "Notes":
                        study.country, study.mortality_stratum = parse_location(body)
                    else:
                        for prefix, col in ROB_DOMAINS.items():
                            if head.lower().startswith(prefix):
                                study.rob[col] = body.lower().replace(" risk", "").strip()
        elif title.startswith("Characteristics of excluded studies"):
            for tr in sec.iter("tr"):
                cells = [_t(c) for c in tr if c.tag in ("td", "th")]
                if len(cells) >= 2 and cells[0] != "Study":
                    study = by_id.get(study_key(cells[0]))
                    if study is not None:
                        study.reason = _ascii_dash(cells[1])


def _num(s: str) -> float | None:
    s = _ascii_dash(s).strip()
    try:
        return float(s)
    except ValueError:
        return None


def _targets(root: ET.Element) -> list[PooledTarget]:
    targets = []
    for tw in root.iter("table-wrap"):
        if not _t(tw.find("label")).startswith("Comparison"):
            continue
        for tr in tw.iter("tr"):
            cells = [_t(c) for c in tr if c.tag in ("td", "th")]
            if len(cells) != 5 or not re.match(r"\d+\.\d+", cells[0]):
                continue
            analysis, _, title = cells[0].partition(" ")
            est = lo = hi = None
            m = re.match(r"(\S+)\s*\[(\S+),\s*(\S+)\]", _ascii_dash(cells[4]))
            if m:
                est, lo, hi = (_num(g) for g in m.groups())
            targets.append(PooledTarget(
                analysis=analysis, title=title,
                n_studies=int(cells[1]) if cells[1].isdigit() else None,
                n_participants=int(cells[2]) if cells[2].isdigit() else None,
                method=_ascii_dash(cells[3]), estimate=est, ci_low=lo, ci_high=hi,
            ))
    return targets


def load_review(xml_path: Path | str) -> Review:
    root = ET.parse(xml_path).getroot()
    studies = _study_lists(root)
    _characteristics(root, {s.study_id: s for s in studies})
    return Review(studies=studies, targets=_targets(root))


def write_gold(review: Review, out_dir: Path) -> dict[str, int]:
    out_dir.mkdir(parents=True, exist_ok=True)
    inc_cols = ["study_id", "year", "pmids", "pmcids", "title", "country", "mortality_stratum",
                "organisms", "genera", *ROB_COLUMNS]
    with open(out_dir / "included_studies.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=inc_cols)
        w.writeheader()
        for s in review.by_status("included"):
            w.writerow({
                "study_id": s.study_id, "year": s.year, "pmids": ";".join(s.pmids),
                "pmcids": ";".join(s.pmcids), "title": s.title, "country": s.country,
                "mortality_stratum": s.mortality_stratum,
                "organisms": ";".join(sorted(s.organisms)),
                "genera": ";".join(sorted(genera(s.organisms))),
                **{c: s.rob.get(c, "") for c in ROB_COLUMNS},
            })
    with open(out_dir / "excluded_studies.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["study_id", "year", "pmids", "pmcids", "title", "reason"])
        w.writeheader()
        for s in review.by_status("excluded"):
            w.writerow({"study_id": s.study_id, "year": s.year, "pmids": ";".join(s.pmids),
                        "pmcids": ";".join(s.pmcids), "title": s.title, "reason": s.reason})
    with open(out_dir / "pooled_targets.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(PooledTarget.__dataclass_fields__))
        w.writeheader()
        for t in review.targets:
            w.writerow(t.__dict__)
    return {k: len(review.by_status(k)) for k in ("included", "excluded", "ongoing")} | {
        "pooled_targets": len(review.targets)}


def read_gold(gold_dir: Path) -> tuple[list[dict], list[dict]]:
    with open(gold_dir / "included_studies.csv") as f:
        inc = list(csv.DictReader(f))
    with open(gold_dir / "excluded_studies.csv") as f:
        exc = list(csv.DictReader(f))
    return inc, exc


__all__ = ["load_review", "write_gold", "read_gold", "parse_location", "ROB_COLUMNS"]
