"""Command-line entry point: `probevid <command>`."""
from __future__ import annotations

import argparse
import csv
import json
import sys

from . import config, db
from .evaluate import (cost_summary, eligibility_eval, extraction_eval, screening_eval, search_recall,
                       write_report)
from .extract import study_outcomes, study_sources
from .gold import load_review, read_gold, write_gold
from .llm import TASKS, Runner, estimate_cost
from .ncbi import EUtils
from .pubmed import Record, parse_pubmed_xml

GOLD_XML = config.WORK_DIR / "gold" / f"{config.GOLD_PMCID}.xml"


def cmd_gold(args, con) -> None:
    if not GOLD_XML.exists():
        GOLD_XML.parent.mkdir(parents=True, exist_ok=True)
        xml_text = next(EUtils().efetch_xml([config.GOLD_PMCID.removeprefix("PMC")], db="pmc"))
        GOLD_XML.write_text(xml_text)
    counts = write_gold(load_review(GOLD_XML), config.GOLD_DIR)
    inc, exc = read_gold(config.GOLD_DIR)
    counts["gold_pmid_rows"] = db.load_gold(con, inc, exc)
    print(json.dumps(counts))


def cmd_search(args, con) -> None:
    e = EUtils()
    ids = e.esearch(config.PUBMED_QUERY, maxdate=config.SEARCH_END_DATE)
    print(f"PubMed query: {len(ids)} records up to {config.SEARCH_END_DATE}")
    n = sum(db.upsert_records(con, (r.as_row() for r in parse_pubmed_xml(x)), in_search=True)
            for x in e.efetch_xml(ids))
    inc, exc = read_gold(config.GOLD_DIR)
    gold_pmids = sorted({p for r in inc + exc for p in r["pmids"].split(";") if p})
    missing = [p for p in gold_pmids if not con.execute("SELECT 1 FROM records WHERE pmid=?", (p,)).fetchone()]
    m = sum(db.upsert_records(con, (r.as_row() for r in parse_pubmed_xml(x)), in_search=False)
            for x in e.efetch_xml(missing)) if missing else 0
    # Fill PMC IDs the PubMed record lacks but the review lists.
    for r in inc + exc:
        for pmid, pmcid in zip(r["pmids"].split(";"), r["pmcids"].split(";") if r["pmcids"] else []):
            con.execute("UPDATE records SET pmcid = ? WHERE pmid = ? AND COALESCE(pmcid, '') = ''", (pmcid, pmid))
    con.commit()
    print(f"stored {n} search records and {m} extra gold records")
    print(json.dumps(search_recall(con, config.GOLD_DIR)))


def cmd_fulltext(args, con) -> None:
    from .fulltext import fetch_fulltexts
    rows = con.execute("""SELECT r.pmid, r.pmcid FROM records r JOIN gold g ON g.pmid = r.pmid
                          WHERE COALESCE(r.pmcid, '') != ''""").fetchall()
    print(json.dumps(fetch_fulltexts(con, EUtils(), {r["pmid"]: r["pmcid"] for r in rows})))


def task_items(con, task: str) -> list[tuple[str, str]]:
    if task == "screen_ta":
        rows = con.execute("SELECT * FROM records WHERE in_search = 1 ORDER BY pmid").fetchall()
        return [(r["pmid"], Record(pmid=r["pmid"], title=r["title"], abstract=r["abstract"] or "",
                                   year=r["year"], pub_types=(r["pub_types"] or "").split("; ")).screening_text())
                for r in rows]
    if task == "eligibility":
        # One decision per article. A few articles are cited for two Cochrane studies
        # (e.g. an included trial and an excluded companion report); the article's gold
        # label is "included" if any of its studies was included (v_gold_pmid).
        items: dict[str, str] = {}
        for st in ("included", "excluded"):
            for s in study_sources(con, st):
                items.setdefault(s["pmid"], s["text"])
        return list(items.items())
    if task == "extract":
        return [(s["study_id"], s["text"]) for s in study_sources(con, "included")]
    raise ValueError(task)


def store(con, task: str, model: str, results: dict) -> None:
    if task in ("screen_ta", "eligibility"):
        stage = "title_abstract" if task == "screen_ta" else "eligibility"
        for pmid, d in results.items():
            con.execute("INSERT OR REPLACE INTO screening VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (pmid, stage, model, d.decision, d.reason, d.confidence, d.rationale))
    else:
        sources = {s["study_id"]: s for s in study_sources(con, "included")}
        for study_id, ex in results.items():
            src = sources[study_id]
            out = study_outcomes(study_id, ex, src["text"])
            checks = out["checks"].values()
            con.execute("INSERT OR REPLACE INTO extraction VALUES (?, ?, ?, ?, ?, ?)",
                        (study_id, model, src["source"], ex.model_dump_json(),
                         sum(c.quotes_total for c in checks), sum(c.quotes_found for c in checks)))
            con.execute("DELETE FROM effect_binary WHERE study_id = ? AND model = ?", (study_id, model))
            con.execute("DELETE FROM effect_continuous WHERE study_id = ? AND model = ?", (study_id, model))
            if b := out["binary"]:
                con.execute("INSERT INTO effect_binary VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (study_id, model, b["ev_pro"], b["n_pro"], b["ev_ctl"], b["n_ctl"], int(b["verified"])))
            if c := out["continuous"]:
                con.execute("INSERT INTO effect_continuous VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (study_id, model, c["m_pro"], c["sd_pro"], c["n_pro"], c["m_ctl"], c["sd_ctl"],
                             c["n_ctl"], int(c["approximated"]), int(c["verified"])))
    con.commit()


def cmd_estimate(args, con) -> None:
    for task in TASKS.values():
        texts = [t for _, t in task_items(con, task.name)]
        for model in args.models:
            print(json.dumps(estimate_cost(task, texts, model)))


def cmd_run(args, con) -> None:
    task = TASKS[args.task]
    runner = Runner(con, model=args.model)
    if args.collect:
        if args.wait:
            runner.wait(args.collect)
        results = runner.collect_batch(args.collect)
        store(con, task.name, args.model, results)
        print(f"stored {len(results)} parsed results")
        return
    items = task_items(con, task.name)
    if not args.redo:
        done = {r["item_id"] for r in con.execute(
            "SELECT item_id FROM llm_calls WHERE task = ? AND model = ? AND status IN ('succeeded', 'submitted')",
            (task.name, args.model))}
        items = [it for it in items if it[0] not in done]
    if args.limit:
        items = items[: args.limit]
    if not items:
        print("nothing to do")
        return
    est = estimate_cost(task, [t for _, t in items], args.model, batch=not args.sync)
    print(f"{len(items)} items, estimated ${est['usd']:.2f} on {args.model}")
    if not args.yes:
        print("re-run with --yes to send the requests")
        return
    if args.sync:
        results = {}
        for item_id, text in items:
            if (parsed := runner.run_sync(task, item_id, text)) is not None:
                results[item_id] = parsed
        store(con, task.name, args.model, results)
        print(f"stored {len(results)}/{len(items)} parsed results")
    else:
        print("submitted batch", runner.submit_batch(task, items))


def cmd_rescore(args, con) -> None:
    """Re-run quote verification and effect derivation on stored extractions (no API calls)."""
    from .schemas import StudyExtraction
    rows = con.execute("SELECT study_id, data_json FROM extraction WHERE model = ?", (args.model,)).fetchall()
    store(con, "extract", args.model, {r["study_id"]: StudyExtraction.model_validate_json(r["data_json"]) for r in rows})
    print(f"rescored {len(rows)} extractions")


def cmd_status(args, con) -> None:
    b = Runner(con).batch_status(args.batch_id)
    print(b.processing_status, b.request_counts)


def cmd_evaluate(args, con) -> None:
    config.RESULTS_DIR.mkdir(exist_ok=True)
    metrics = {
        "model": args.model,
        "search": search_recall(con, config.GOLD_DIR),
        "screening_title_abstract": screening_eval(con, args.model),
        "eligibility": eligibility_eval(con, args.model, config.RESULTS_DIR / "eligibility_disagreements.csv"),
        "extraction": extraction_eval(con, args.model, config.GOLD_DIR),
        "cost": cost_summary(con),
    }
    write_report(metrics, config.RESULTS_DIR / "metrics.json")
    print(json.dumps(metrics, indent=2, default=str))


def cmd_export(args, con) -> None:
    config.RESULTS_DIR.mkdir(exist_ok=True)
    for table in ("effect_binary", "effect_continuous"):
        rows = con.execute(f"SELECT * FROM {table} WHERE model = ?", (args.model,)).fetchall()  # noqa: S608
        path = config.RESULTS_DIR / f"{table}.csv"
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(rows[0].keys() if rows else [])
            w.writerows(tuple(r) for r in rows)
        print(f"{path}: {len(rows)} studies")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="probevid", description=__doc__)
    p.add_argument("--db", default=str(config.DB_PATH))
    p.add_argument("--model", default=config.DEFAULT_MODEL)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("gold", help="download the Cochrane review and write gold tables")
    sub.add_parser("search", help="run the PubMed search and fetch records")
    sub.add_parser("fulltext", help="fetch open-access full text for gold studies")
    e = sub.add_parser("estimate", help="estimate API cost per task")
    e.add_argument("--models", nargs="+", default=[config.DEFAULT_MODEL])
    r = sub.add_parser("run", help="run an LLM task (batch by default)")
    r.add_argument("task", choices=list(TASKS))
    r.add_argument("--limit", type=int)
    r.add_argument("--sync", action="store_true", help="send requests one by one instead of a batch")
    r.add_argument("--collect", metavar="BATCH_ID", help="collect a finished batch")
    r.add_argument("--wait", action="store_true", help="with --collect, poll until the batch ends")
    r.add_argument("--redo", action="store_true", help="include items that already have a result")
    r.add_argument("--yes", action="store_true", help="actually send requests (costs money)")
    s = sub.add_parser("status", help="show batch status")
    s.add_argument("batch_id")
    sub.add_parser("rescore", help="re-verify quotes and re-derive effects from stored extractions")
    sub.add_parser("evaluate", help="compare every stage with the Cochrane review")
    sub.add_parser("export", help="write study-level effect tables for R")
    args = p.parse_args(argv)
    con = db.connect(args.db)
    {"gold": cmd_gold, "search": cmd_search, "fulltext": cmd_fulltext, "estimate": cmd_estimate,
     "run": cmd_run, "status": cmd_status, "rescore": cmd_rescore, "evaluate": cmd_evaluate,
     "export": cmd_export}[args.cmd](args, con)


if __name__ == "__main__":
    sys.exit(main())
