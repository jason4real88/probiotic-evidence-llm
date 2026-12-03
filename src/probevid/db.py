"""SQLite store. Every stage writes here, and the evaluation is a set of SQL views."""
from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    pmid        TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    abstract    TEXT,
    journal     TEXT,
    year        INTEGER,
    language    TEXT,
    pub_types   TEXT,
    doi         TEXT,
    pmcid       TEXT,
    in_search   INTEGER NOT NULL DEFAULT 0,   -- 1 if returned by our PubMed query
    added_at    TEXT
);

-- Cochrane decisions, one row per (study, PubMed ID).
CREATE TABLE IF NOT EXISTS gold (
    study_id    TEXT NOT NULL,
    pmid        TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('included', 'excluded', 'ongoing')),
    PRIMARY KEY (study_id, pmid)
);

-- One row per Claude request, with token usage and cost.
CREATE TABLE IF NOT EXISTS llm_calls (
    custom_id           TEXT NOT NULL,
    task                TEXT NOT NULL,
    item_id             TEXT NOT NULL,
    model               TEXT NOT NULL,
    mode                TEXT NOT NULL,          -- batch | sync
    batch_id            TEXT,
    status              TEXT NOT NULL,          -- succeeded | refused | errored | expired | canceled | invalid_output
    stop_reason         TEXT,
    input_tokens        INTEGER DEFAULT 0,
    output_tokens       INTEGER DEFAULT 0,
    cache_read_tokens   INTEGER DEFAULT 0,
    cache_write_tokens  INTEGER DEFAULT 0,
    cost_usd            REAL DEFAULT 0,
    output_json         TEXT,
    error               TEXT,
    created_at          TEXT,
    PRIMARY KEY (custom_id, model)      -- the same record can be run on several models
);

CREATE TABLE IF NOT EXISTS screening (
    pmid        TEXT NOT NULL,
    stage       TEXT NOT NULL,                  -- title_abstract | eligibility
    model       TEXT NOT NULL,
    decision    TEXT NOT NULL,                  -- include | exclude | unsure
    reason      TEXT,
    confidence  TEXT,
    rationale   TEXT,
    PRIMARY KEY (pmid, stage, model)
);

CREATE TABLE IF NOT EXISTS fulltext (
    pmcid       TEXT PRIMARY KEY,
    pmid        TEXT,
    body        TEXT NOT NULL,
    n_chars     INTEGER
);

CREATE TABLE IF NOT EXISTS extraction (
    study_id            TEXT NOT NULL,
    model               TEXT NOT NULL,
    source              TEXT NOT NULL,          -- abstract | fulltext
    data_json           TEXT NOT NULL,
    n_quotes            INTEGER,
    n_quotes_verified   INTEGER,
    PRIMARY KEY (study_id, model)
);

-- Study-level outcome data derived from extraction (probiotic arms pooled vs control arms
-- pooled), ready for metafor. verified = every number traced to a verbatim source quote.
CREATE TABLE IF NOT EXISTS effect_binary (
    study_id TEXT NOT NULL, model TEXT NOT NULL,
    ev_pro INTEGER, n_pro INTEGER, ev_ctl INTEGER, n_ctl INTEGER,
    verified INTEGER NOT NULL,
    PRIMARY KEY (study_id, model)
);

CREATE TABLE IF NOT EXISTS effect_continuous (
    study_id TEXT NOT NULL, model TEXT NOT NULL,
    m_pro REAL, sd_pro REAL, n_pro INTEGER, m_ctl REAL, sd_ctl REAL, n_ctl INTEGER,
    approximated INTEGER NOT NULL, verified INTEGER NOT NULL,
    PRIMARY KEY (study_id, model)
);

CREATE VIEW IF NOT EXISTS v_gold_pmid AS
SELECT pmid,
       MAX(status = 'included') AS is_included,
       MAX(status = 'excluded') AS is_excluded,
       GROUP_CONCAT(study_id, '; ') AS study_ids
FROM gold GROUP BY pmid;

-- Title/abstract screening against the Cochrane inclusion list, over our search results.
CREATE VIEW IF NOT EXISTS v_screen_eval AS
SELECT s.model, s.pmid, s.decision, s.reason, s.confidence,
       COALESCE(g.is_included, 0) AS gold_included, g.study_ids
FROM screening s
JOIN records r ON r.pmid = s.pmid AND r.in_search = 1
LEFT JOIN v_gold_pmid g ON g.pmid = s.pmid
WHERE s.stage = 'title_abstract';

-- Final eligibility decisions on studies Cochrane assessed in full text (included vs excluded).
CREATE VIEW IF NOT EXISTS v_eligibility_eval AS
SELECT s.model, s.pmid, s.decision, s.reason, g.is_included AS gold_included, g.study_ids
FROM screening s JOIN v_gold_pmid g ON g.pmid = s.pmid
WHERE s.stage = 'eligibility' AND (g.is_included = 1 OR g.is_excluded = 1);

CREATE VIEW IF NOT EXISTS v_cost AS
SELECT task, model, mode, COUNT(*) AS n_calls,
       SUM(status = 'succeeded') AS n_ok, SUM(status = 'refused') AS n_refused,
       SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens,
       SUM(cache_read_tokens) AS cache_read_tokens, ROUND(SUM(cost_usd), 4) AS cost_usd
FROM llm_calls GROUP BY task, model, mode;
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: Path | str) -> sqlite3.Connection:
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    return con


def upsert_records(con: sqlite3.Connection, rows: Iterable[dict], in_search: bool) -> int:
    n = 0
    for row in rows:
        con.execute(
            """INSERT INTO records (pmid, title, abstract, journal, year, language, pub_types, doi, pmcid, in_search, added_at)
               VALUES (:pmid, :title, :abstract, :journal, :year, :language, :pub_types, :doi, :pmcid, :in_search, :added_at)
               ON CONFLICT(pmid) DO UPDATE SET
                 title=excluded.title, abstract=excluded.abstract, journal=excluded.journal, year=excluded.year,
                 language=excluded.language, pub_types=excluded.pub_types, doi=excluded.doi,
                 pmcid=COALESCE(NULLIF(excluded.pmcid, ''), records.pmcid),
                 in_search=MAX(records.in_search, excluded.in_search)""",
            {**row, "in_search": int(in_search), "added_at": now()},
        )
        n += 1
    con.commit()
    return n


def load_gold(con: sqlite3.Connection, included: list[dict], excluded: list[dict]) -> int:
    con.execute("DELETE FROM gold")
    n = 0
    for status, rows in (("included", included), ("excluded", excluded)):
        for row in rows:
            for pmid in filter(None, row["pmids"].split(";")):
                con.execute("INSERT OR IGNORE INTO gold VALUES (?, ?, ?)", (row["study_id"], pmid, status))
                n += 1
    con.commit()
    return n
