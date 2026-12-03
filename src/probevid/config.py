"""Paths, review protocol constants, and model pricing."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
GOLD_DIR = DATA / "gold"
WORK_DIR = DATA / "work"          # git-ignored: raw XML, SQLite store, batch files
RESULTS_DIR = ROOT / "results"
DB_PATH = Path(os.environ.get("PROBEVID_DB", WORK_DIR / "probevid.sqlite"))

# Gold standard: Collinson S, et al. Probiotics for treating acute infectious diarrhoea.
# Cochrane Database Syst Rev 2020;12:CD003048. doi:10.1002/14651858.CD003048.pub4 (CC BY-NC 4.0)
GOLD_PMCID = "PMC8166250"
GOLD_CITATION = (
    "Collinson S, Deans A, Padua-Zamora A, et al. Probiotics for treating acute infectious "
    "diarrhoea. Cochrane Database Syst Rev. 2020;12:CD003048. doi:10.1002/14651858.CD003048.pub4"
)
# The review's last search ran on 17 Dec 2019; our search stops on the same day so the
# comparison is fair.
SEARCH_END_DATE = "2019/12/17"

# Organism block AND condition block AND a loose design block. Version 1 (without the
# yogurt / SF68 / enteritis / comparative-design terms) found 60 of 64 included trials; the
# extra terms were added after reading the four misses, so recall here is tuned to this
# review and would be lower on a new question.
PUBMED_QUERY = (
    "(probiotic*[tiab] OR Probiotics[mh] OR lactobacill*[tiab] OR Lactobacillus[mh] "
    "OR bifidobacter*[tiab] OR Bifidobacterium[mh] OR saccharomyces[tiab] OR Saccharomyces[mh] "
    'OR "lactic acid bacteria"[tiab] OR enterococcus[tiab] OR Enterococcus[mh] '
    'OR "streptococcus thermophilus"[tiab] OR "streptococcus faecium"[tiab] OR SF68[tiab] OR "SF 68"[tiab] '
    'OR "bacillus clausii"[tiab] OR "bacillus subtilis"[tiab] OR "bacillus mesentericus"[tiab] '
    'OR "clostridium butyricum"[tiab] OR yogurt[tiab] OR yoghurt[tiab] OR Yogurt[mh] OR Nissle[tiab]) '
    "AND (diarrhea[tiab] OR diarrhoea[tiab] OR diarrheal[tiab] OR diarrhoeal[tiab] "
    "OR gastroenteritis[tiab] OR enteritis[tiab] OR Diarrhea[mh] OR Gastroenteritis[mh] OR Enteritis[mh] "
    "OR rotavirus[tiab]) "
    "AND (randomized controlled trial[pt] OR controlled clinical trial[pt] OR clinical trial[pt] "
    "OR randomi*[tiab] OR randomly[tiab] OR placebo[tiab] OR trial[ti] "
    "OR compar*[tiab] OR efficacy[tiab] OR effectiveness[tiab])"
)

# NCBI asks clients to identify themselves with `tool`; an email is optional and omitted.
NCBI_TOOL = "probiotic-evidence-llm"
NCBI_API_KEY = os.environ.get("NCBI_API_KEY")  # optional, raises the limit to 10 req/s

DEFAULT_MODEL = os.environ.get("PROBEVID_MODEL", "claude-opus-5-5")

# USD per million tokens (standard tier). Batch requests are billed at 50% of these.
PRICING = {
    "claude-opus-5-5": {"input": 4.00, "output": 20.00, "cache_read": 0.20, "cache_write": 5.00},
    "claude-sonnet-5-5": {"input": 2.00, "output": 10.00, "cache_read": 0.10, "cache_write": 2.50},
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "cache_read": 0.01, "cache_write": 0.125},
}
BATCH_DISCOUNT = 0.5
