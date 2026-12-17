"""Build the data files behind the static explorer in docs/ (GitHub Pages).

Reads the SQLite store from a finished run (data/work/probevid.sqlite), the gold
tables in data/gold/ and the R output in results/. Nothing is re-run and no API
is called.

    .venv/bin/python analysis/build_site.py

Publishes bibliographic fields (title, journal, year, PMID) and the model's own
decisions and short rationales. Abstracts, full texts and the verbatim evidence
quotes stay out of the site: they belong to the publishers.
"""
from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path

from probevid.gold import read_gold
from probevid.normalize import canonical_country, canonical_organisms, split_countries
from probevid.schemas import StudyExtraction

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "work" / "probevid.sqlite"
GOLD = ROOT / "data" / "gold"
RESULTS = ROOT / "results"
OUT = ROOT / "docs" / "data"
MODEL = "claude-haiku-5-5"
DECISION = {"include": "i", "unsure": "u", "exclude": "e"}


def write(name: str, obj) -> None:
    path = OUT / name
    path.write_text(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))
    print(f"{name:24s} {path.stat().st_size / 1e3:8.1f} kB")


def read_csv(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def num(v: str):
    if v in ("", None):
        return None
    f = float(v)
    return int(f) if f.is_integer() and "." not in v else f


def screening(con: sqlite3.Connection) -> None:
    """Every record the PubMed search returned, with the title/abstract decision."""
    rows = con.execute("""
        SELECT r.pmid, r.title, r.year, r.journal, e.decision, e.reason, s.confidence, s.rationale,
               e.gold_included, e.study_ids
        FROM v_screen_eval e
        JOIN records r USING (pmid)
        JOIN screening s ON s.pmid = e.pmid AND s.stage = 'title_abstract' AND s.model = e.model
        WHERE e.model = ?
        ORDER BY r.year DESC, r.pmid""", (MODEL,)).fetchall()
    write("screening.json", {
        "fields": ["pmid", "title", "year", "journal", "decision", "reason", "confidence", "rationale",
                   "gold", "study_ids"],
        "rows": [[r[0], r[1], r[2], r[3], DECISION[r[4]], r[5], r[6], r[7], int(r[8] or 0), r[9]] for r in rows],
    })


def eligibility(con: sqlite3.Connection) -> None:
    _, exc = read_gold(GOLD)
    reasons = {e["study_id"]: e["reason"] for e in exc}
    rows = con.execute("""
        SELECT e.pmid, r.title, r.year, e.decision, e.reason, s.rationale, e.gold_included, e.study_ids
        FROM v_eligibility_eval e
        JOIN records r USING (pmid)
        JOIN screening s ON s.pmid = e.pmid AND s.stage = 'eligibility' AND s.model = e.model
        WHERE e.model = ?
        ORDER BY e.study_ids""", (MODEL,)).fetchall()
    write("eligibility.json", [{
        "pmid": r[0], "title": r[1], "year": r[2], "decision": r[3], "reason": r[4], "rationale": r[5],
        "gold": "included" if r[6] else "excluded", "study_ids": r[7],
        "cochrane_reason": reasons.get(r[7]) or None,
    } for r in rows])


def trials(con: sqlite3.Connection) -> dict:
    """Per-trial extraction scored against the review's tables (same rules as `probevid evaluate`)."""
    inc, _ = read_gold(GOLD)
    gold = {g["study_id"]: g for g in inc}
    out = []
    for study_id, source, n_q, n_ok, data in con.execute(
            "SELECT study_id, source, n_quotes, n_quotes_verified, data_json FROM extraction WHERE model = ? ORDER BY study_id",
            (MODEL,)):
        g = gold.get(study_id)
        if g is None:
            continue
        ex = StudyExtraction.model_validate_json(data)
        pred_sp = sorted(canonical_organisms([o for a in ex.arms if a.role == "probiotic" for o in a.organisms]))
        gold_sp = sorted(filter(None, g["organisms"].split(";")))
        pred_c = sorted({canonical_country(c) for c in ex.countries} - {None})
        gold_c = sorted(split_countries(g["country"])) if g["country"] and g["country"] != "multinational" else []
        out.append({
            "study_id": study_id, "year": num(g["year"]), "title": g["title"],
            "pmid": (g["pmids"] or "").split(";")[0] or None, "source": source,
            "organisms_model": pred_sp, "organisms_cochrane": gold_sp, "organisms_match": set(pred_sp) == set(gold_sp),
            "country_model": pred_c, "country_cochrane": gold_c or ([g["country"]] if g["country"] else []),
            "quotes": n_q, "quotes_verified": n_ok,
        })
    write("trials.json", out)
    return {t["study_id"]: t for t in out}


def effects(by_id: dict) -> None:
    inc, _ = read_gold(GOLD)
    meta = {g["study_id"]: g for g in inc}

    def info(sid):
        g = meta.get(sid, {})
        return {"title": g.get("title"), "year": num(g.get("year", "")), "pmid": (g.get("pmids") or "").split(";")[0] or None,
                "country": g.get("country") or None, "source": by_id.get(sid, {}).get("source")}

    cont = [{**{k: num(v) if k not in ("study_id", "model") else v for k, v in r.items()}, **info(r["study_id"])}
            for r in read_csv(RESULTS / "effect_continuous.csv")]
    binr = [{**{k: num(v) if k not in ("study_id", "model") else v for k, v in r.items()}, **info(r["study_id"])}
            for r in read_csv(RESULTS / "effect_binary.csv")]
    r_out = [{k: num(v) if k not in ("outcome", "subset", "method") else v for k, v in r.items()}
             for r in read_csv(RESULTS / "meta_analysis.csv")]
    write("effects.json", {"continuous": cont, "binary": binr, "r_results": r_out})


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    screening(con)
    eligibility(con)
    by_id = trials(con)
    effects(by_id)
    write("metrics.json", json.loads((RESULTS / "metrics.json").read_text()))


if __name__ == "__main__":
    main()
