"""Small, polite NCBI E-utilities client (esearch / efetch / elink)."""
from __future__ import annotations

import time
from collections.abc import Iterable, Iterator

import httpx

from . import config

BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def _ssl_trust_system_store() -> None:
    # Use the OS certificate store (corporate / campus proxies re-sign TLS traffic).
    try:
        import truststore

        truststore.inject_into_ssl()
    except ImportError:  # pragma: no cover - optional
        pass


def chunked(items: Iterable[str], size: int) -> Iterator[list[str]]:
    batch: list[str] = []
    for item in items:
        batch.append(item)
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch


class EUtils:
    def __init__(self, client: httpx.Client | None = None, min_interval: float | None = None):
        _ssl_trust_system_store()
        self.client = client or httpx.Client(timeout=60, follow_redirects=True)
        # 3 requests/s without an API key, 10/s with one; stay a little under.
        self.min_interval = min_interval if min_interval is not None else (0.12 if config.NCBI_API_KEY else 0.4)
        self._last = 0.0

    def _params(self, params: dict) -> dict:
        out = {"tool": config.NCBI_TOOL, **params}
        if config.NCBI_API_KEY:
            out["api_key"] = config.NCBI_API_KEY
        return out

    def request(self, endpoint: str, params: dict, method: str = "GET", retries: int = 4) -> httpx.Response:
        url = f"{BASE}/{endpoint}.fcgi"
        for attempt in range(retries + 1):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            try:
                if method == "POST":
                    r = self.client.post(url, data=self._params(params))
                else:
                    r = self.client.get(url, params=self._params(params))
            except httpx.TransportError:
                if attempt == retries:
                    raise
                time.sleep(2**attempt)
                continue
            if r.status_code == 429 or r.status_code >= 500:
                if attempt == retries:
                    r.raise_for_status()
                time.sleep(2**attempt)
                continue
            r.raise_for_status()
            return r
        raise RuntimeError("unreachable")

    def esearch(self, term: str, db: str = "pubmed", maxdate: str | None = None, retmax: int = 10000) -> list[str]:
        params = {"db": db, "term": term, "retmax": retmax, "retmode": "json"}
        if maxdate:
            params.update({"datetype": "pdat", "mindate": "1900/01/01", "maxdate": maxdate})
        data = self.request("esearch", params, method="POST").json()["esearchresult"]
        ids = data.get("idlist", [])
        if int(data.get("count", 0)) > len(ids):
            raise RuntimeError(f"query returned {data['count']} hits; more than retmax={retmax}")
        return ids

    def efetch_xml(self, ids: list[str], db: str = "pubmed", batch_size: int = 200) -> Iterator[str]:
        for batch in chunked(ids, batch_size):
            yield self.request("efetch", {"db": db, "id": ",".join(batch), "retmode": "xml"}, method="POST").text

    def pmid_to_pmcid(self, pmids: list[str]) -> dict[str, str]:
        """Map PubMed IDs to PMC IDs (only articles deposited in PMC have one)."""
        out: dict[str, str] = {}
        for batch in chunked(pmids, 100):
            data = self.request(
                "elink",
                {"dbfrom": "pubmed", "db": "pmc", "linkname": "pubmed_pmc", "retmode": "json",
                 "id": batch},  # repeated id= params keep one linkset per input PMID
                method="POST",
            ).json()
            for ls in data.get("linksets", []):
                src = str(ls.get("ids", [""])[0])
                for lsdb in ls.get("linksetdbs", []):
                    if lsdb.get("linkname") == "pubmed_pmc" and lsdb.get("links"):
                        out[src] = f"PMC{lsdb['links'][0]}"
        return out
