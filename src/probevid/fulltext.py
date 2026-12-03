"""Open-access full text from PMC (JATS XML -> plain text with tables kept as rows)."""
from __future__ import annotations

import re
import sqlite3
import xml.etree.ElementTree as ET

from .ncbi import EUtils

MAX_CHARS = 60_000   # ~15k tokens; long enough for methods + results of a trial report
SKIP_SECTIONS = re.compile(r"^(references?|acknowledg|funding|conflicts? of interest|competing interests|"
                           r"author contributions?|supplementary|abbreviations)", re.I)


def _t(el: ET.Element) -> str:
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip()


def _table_text(tw: ET.Element) -> list[str]:
    lines = []
    for tag in ("label", "caption"):
        el = tw.find(f".//{tag}")
        if el is not None and _t(el):
            lines.append(_t(el))
    for tr in tw.iter("tr"):
        cells = [_t(c) for c in tr if c.tag in ("td", "th")]
        if any(cells):
            lines.append(" | ".join(cells))
    return lines


def jats_to_text(xml_text: str) -> str | None:
    """Return title, abstract and body as plain text, or None if PMC withheld the body."""
    root = ET.fromstring(xml_text)
    article = root.find(".//article") if root.tag != "article" else root
    if article is None or article.find(".//body") is None:
        return None
    out: list[str] = []
    title = article.find(".//front//article-title")
    if title is not None:
        out.append(_t(title))
    for ab in article.findall(".//front//abstract"):
        out.append("Abstract: " + _t(ab))

    def walk(el: ET.Element, depth: int = 0) -> None:
        for child in el:
            if child.tag == "sec":
                st = child.find("title")
                heading = _t(st) if st is not None else ""
                if heading and SKIP_SECTIONS.match(heading):
                    continue
                if heading:
                    out.append(f"\n{'#' * min(depth + 2, 4)} {heading}")
                walk(child, depth + 1)
            elif child.tag == "p":
                out.append(_t(child))
            elif child.tag == "table-wrap":
                out.extend(_table_text(child))
            elif child.tag in ("list", "boxed-text", "disp-quote"):
                out.append(_t(child))

    walk(article.find(".//body"))
    text = "\n".join(s for s in out if s)
    return text[:MAX_CHARS]


def fetch_fulltexts(con: sqlite3.Connection, eutils: EUtils, pmid_pmcid: dict[str, str]) -> dict[str, int]:
    have = {r["pmcid"] for r in con.execute("SELECT pmcid FROM fulltext")}
    todo = {pmid: pmcid for pmid, pmcid in pmid_pmcid.items() if pmcid and pmcid not in have}
    stats = {"requested": len(todo), "stored": 0, "withheld": 0}
    for pmid, pmcid in todo.items():
        xml_text = next(eutils.efetch_xml([pmcid.removeprefix("PMC")], db="pmc"))
        body = jats_to_text(xml_text)
        if body is None:
            stats["withheld"] += 1
            continue
        con.execute("INSERT OR REPLACE INTO fulltext VALUES (?, ?, ?, ?)", (pmcid, pmid, body, len(body)))
        stats["stored"] += 1
    con.commit()
    return stats
