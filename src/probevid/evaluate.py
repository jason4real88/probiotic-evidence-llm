"""Compare each stage with the Cochrane review."""
from __future__ import annotations

import csv
import json
import sqlite3
from collections import Counter
from pathlib import Path

from .gold import read_gold
from .normalize import canonical_country, canonical_organisms, genera, split_countries
from .schemas import ROB_MAP, StudyExtraction


def binary_metrics(pairs: list[tuple[int, int]]) -> dict:
    """pairs of (predicted positive, gold positive)."""
    tp = sum(1 for p, g in pairs if p and g)
    fp = sum(1 for p, g in pairs if p and not g)
    fn = sum(1 for p, g in pairs if not p and g)
    tn = sum(1 for p, g in pairs if not p and not g)
    n = len(pairs)
    sens = tp / (tp + fn) if tp + fn else None
    spec = tn / (tn + fp) if tn + fp else None
    return {
        "n": n, "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "sensitivity": sens, "specificity": spec,
        "precision": tp / (tp + fp) if tp + fp else None,
        # Work saved over sampling at the achieved recall (Cohen et al. 2006).
        "wss": ((tn + fn) / n - (1 - sens)) if n and sens is not None else None,
    }


def cohen_kappa(a: list[str], b: list[str]) -> float | None:
    if not a:
        return None
    labels = sorted(set(a) | set(b))
    n = len(a)
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[l] * cb[l] for l in labels) / n**2
    return None if pe == 1 else (po - pe) / (1 - pe)


def search_recall(con: sqlite3.Connection, gold_dir: Path) -> dict:
    inc, _ = read_gold(gold_dir)
    in_search = {r["pmid"] for r in con.execute("SELECT pmid FROM records WHERE in_search = 1")}
    with_pmid = [r for r in inc if r["pmids"]]
    found = [r["study_id"] for r in with_pmid if set(r["pmids"].split(";")) & in_search]
    return {"records_retrieved": len(in_search), "included_studies": len(inc),
            "included_with_pmid": len(with_pmid), "found": len(found),
            "recall": len(found) / len(with_pmid) if with_pmid else None,
            "missed": sorted({r["study_id"] for r in with_pmid} - set(found))}


def screening_eval(con: sqlite3.Connection, model: str) -> dict:
    rows = con.execute("SELECT * FROM v_screen_eval WHERE model = ?", (model,)).fetchall()
    if not rows:
        return {}
    # Records: unsure goes forward to full text, so it counts as a positive.
    rec = binary_metrics([(r["decision"] != "exclude", r["gold_included"]) for r in rows])
    # Studies: an included study is found if any of its reports goes forward.
    included_of = {}
    for g in con.execute("SELECT pmid, study_id FROM gold WHERE status = 'included'"):
        included_of.setdefault(g["pmid"], []).append(g["study_id"])
    by_study: dict[str, bool] = {}
    for r in rows:
        for sid in included_of.get(r["pmid"], []):
            by_study[sid] = by_study.get(sid, False) or r["decision"] != "exclude"
    rec["studies_found"] = sum(by_study.values())
    rec["studies_total"] = len(by_study)
    rec["missed_studies"] = sorted(s for s, ok in by_study.items() if not ok)
    rec["decisions"] = dict(Counter(r["decision"] for r in rows))
    return rec


def eligibility_eval(con: sqlite3.Connection, model: str, out_csv: Path | None = None) -> dict:
    rows = con.execute("SELECT * FROM v_eligibility_eval WHERE model = ?", (model,)).fetchall()
    if not rows:
        return {}
    m = binary_metrics([(r["decision"] != "exclude", r["gold_included"]) for r in rows])
    strict = binary_metrics([(r["decision"] == "include", r["gold_included"]) for r in rows])
    m["kappa_include_vs_exclude"] = cohen_kappa(
        ["include" if r["decision"] != "exclude" else "exclude" for r in rows],
        ["include" if r["gold_included"] else "exclude" for r in rows])
    m["unsure_as_exclude"] = {k: strict[k] for k in ("sensitivity", "specificity")}
    m["decisions"] = dict(Counter(r["decision"] for r in rows))
    if out_csv:
        _, exc = read_gold(Path(__file__).resolve().parents[2] / "data" / "gold")
        reasons = {e["study_id"]: e["reason"] for e in exc}
        with open(out_csv, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["study_ids", "pmid", "gold", "model_decision", "model_reason", "cochrane_exclusion_reason"])
            for r in rows:
                if (r["decision"] != "exclude") != bool(r["gold_included"]):
                    w.writerow([r["study_ids"], r["pmid"], "included" if r["gold_included"] else "excluded",
                                r["decision"], r["reason"], reasons.get(r["study_ids"], "")])
    return m


def extraction_eval(con: sqlite3.Connection, model: str, gold_dir: Path) -> dict:
    inc, _ = read_gold(gold_dir)
    gold = {r["study_id"]: r for r in inc}
    rows = con.execute("SELECT * FROM extraction WHERE model = ?", (model,)).fetchall()
    if not rows:
        return {}
    country_ok, country_given, sp_exact, genus_exact, jacc = [], [], [], [], []
    rob_pairs: dict[str, dict[str, tuple[list[str], list[str]]]] = {
        src: {c: ([], []) for c in ROB_MAP.values()} for src in ("all", "fulltext", "abstract")}
    by_source = Counter()
    quotes_total = quotes_found = 0
    for r in rows:
        g = gold.get(r["study_id"])
        if g is None:
            continue
        by_source[r["source"]] += 1
        quotes_total += r["n_quotes"] or 0
        quotes_found += r["n_quotes_verified"] or 0
        ex = StudyExtraction.model_validate_json(r["data_json"])
        if g["country"] and g["country"] != "multinational":
            pred = {canonical_country(c) for c in ex.countries}
            country_given.append(bool(pred))   # abstracts often do not say where the trial ran
            country_ok.append(pred == split_countries(g["country"]))
        gold_sp = set(filter(None, g["organisms"].split(";")))
        pred_sp = canonical_organisms([o for a in ex.arms if a.role == "probiotic" for o in a.organisms])
        sp_exact.append(pred_sp == gold_sp)
        genus_exact.append(genera(pred_sp) == genera(gold_sp))
        jacc.append(len(pred_sp & gold_sp) / len(pred_sp | gold_sp) if pred_sp | gold_sp else 1.0)
        for field, col in ROB_MAP.items():
            if g[col]:
                for src in ("all", r["source"]):
                    rob_pairs[src][col][0].append(getattr(ex.risk_of_bias, field).judgement)
                    rob_pairs[src][col][1].append(g[col])
    mean = lambda xs: sum(xs) / len(xs) if xs else None  # noqa: E731
    given_ok = [ok for ok, given in zip(country_ok, country_given) if given]
    return {
        "studies": len(rows), "by_source": dict(by_source),
        "country_n": len(country_ok), "country_reported": mean(country_given),
        "country_accuracy_when_reported": mean(given_ok), "country_accuracy_overall": mean(country_ok),
        "organism_species_exact": mean(sp_exact), "organism_genus_exact": mean(genus_exact),
        "organism_jaccard": mean(jacc),
        "quote_verification_rate": quotes_found / quotes_total if quotes_total else None,
        "risk_of_bias": {
            src: {col: {"n": len(p), "agreement": mean([x == y for x, y in zip(p, g)]),
                        "kappa": cohen_kappa(p, g), "model_unclear": mean([x == "unclear" for x in p])}
                  for col, (p, g) in pairs.items()}
            for src, pairs in rob_pairs.items()
        },
    }


def cost_summary(con: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in con.execute("SELECT * FROM v_cost")]


def write_report(metrics: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(metrics, indent=2, default=str))
