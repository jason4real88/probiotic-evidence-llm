"""Parse PubMed efetch XML into flat records."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field


@dataclass
class Record:
    pmid: str
    title: str
    abstract: str
    journal: str = ""
    year: int | None = None
    language: str = ""
    pub_types: list[str] = field(default_factory=list)
    doi: str = ""
    pmcid: str = ""

    def as_row(self) -> dict:
        row = asdict(self)
        row["pub_types"] = "; ".join(self.pub_types)
        return row

    def screening_text(self) -> str:
        """What the screener sees: title, publication types, and abstract."""
        parts = [f"Title: {self.title}"]
        if self.pub_types:
            parts.append(f"Publication type: {', '.join(self.pub_types)}")
        if self.year:
            parts.append(f"Year: {self.year}")
        parts.append(f"Abstract: {self.abstract or '(no abstract available)'}")
        return "\n".join(parts)


def _text(el: ET.Element | None) -> str:
    if el is None:
        return ""
    return re.sub(r"\s+", " ", "".join(el.itertext())).strip()


def _year(article: ET.Element) -> int | None:
    for path in (".//Article/Journal/JournalIssue/PubDate/Year", ".//Article/ArticleDate/Year",
                 ".//Article/Journal/JournalIssue/PubDate/MedlineDate"):
        el = article.find(path)
        if el is not None and el.text:
            m = re.search(r"(1[89]|20)\d\d", el.text)
            if m:
                return int(m.group(0))
    return None


def parse_pubmed_xml(xml_text: str) -> list[Record]:
    root = ET.fromstring(xml_text)
    records = []
    for art in root.iter("PubmedArticle"):
        pmid = _text(art.find("./MedlineCitation/PMID"))
        title = _text(art.find(".//Article/ArticleTitle"))
        parts = []
        for ab in art.findall(".//Article/Abstract/AbstractText"):
            label = ab.get("Label")
            body = _text(ab)
            parts.append(f"{label}: {body}" if label and body else body)
        ids = {i.get("IdType"): (i.text or "").strip() for i in art.findall("./PubmedData/ArticleIdList/ArticleId")}
        records.append(
            Record(
                pmid=pmid,
                title=title,
                abstract=" ".join(p for p in parts if p),
                journal=_text(art.find(".//Article/Journal/Title")),
                year=_year(art),
                language=_text(art.find(".//Article/Language")),
                pub_types=[_text(p) for p in art.findall(".//Article/PublicationTypeList/PublicationType")],
                doi=ids.get("doi", ""),
                pmcid=ids.get("pmc", ""),
            )
        )
    return records
