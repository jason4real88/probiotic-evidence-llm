"""Canonical names for probiotic organisms and countries.

The Cochrane tables and the model's output both go through these functions before they
are compared, so "L. casei strain GG", "Lactobacillus GG" and "Lacticaseibacillus
rhamnosus GG" all become "Lactobacillus rhamnosus".
"""
from __future__ import annotations

import re

# Post-2020 genus names and common misspellings -> the names the review uses.
GENUS_ALIASES = {
    "lactobacillus": "Lactobacillus", "lactobacilli": "Lactobacillus", "lactobacilus": "Lactobacillus",
    "lacticaseibacillus": "Lactobacillus", "limosilactobacillus": "Lactobacillus",
    "lactiplantibacillus": "Lactobacillus", "ligilactobacillus": "Lactobacillus",
    "bifidobacterium": "Bifidobacterium", "bifidobacteria": "Bifidobacterium",
    "saccharomyces": "Saccharomyces", "streptococcus": "Streptococcus",
    "enterococcus": "Enterococcus", "bacillus": "Bacillus", "lactococcus": "Lactococcus",
    "escherichia": "Escherichia", "clostridium": "Clostridium", "pediococcus": "Pediococcus",
    "leuconostoc": "Leuconostoc", "weizmannia": "Bacillus",
}

# Species epithets we recognise, mapped to (genus, species) after taxonomy fixes.
SPECIES = {
    ("Lactobacillus", "acidophilus"), ("Lactobacillus", "rhamnosus"), ("Lactobacillus", "casei"),
    ("Lactobacillus", "paracasei"), ("Lactobacillus", "reuteri"), ("Lactobacillus", "plantarum"),
    ("Lactobacillus", "delbrueckii"), ("Lactobacillus", "fermentum"), ("Lactobacillus", "helveticus"),
    ("Lactobacillus", "johnsonii"), ("Lactobacillus", "gasseri"), ("Lactobacillus", "salivarius"),
    ("Lactobacillus", "brevis"), ("Lactobacillus", "lactis"),
    ("Bifidobacterium", "bifidum"), ("Bifidobacterium", "longum"), ("Bifidobacterium", "breve"),
    ("Bifidobacterium", "animalis"), ("Bifidobacterium", "adolescentis"),
    ("Saccharomyces", "boulardii"), ("Streptococcus", "thermophilus"),
    ("Enterococcus", "faecium"), ("Enterococcus", "faecalis"),
    ("Bacillus", "clausii"), ("Bacillus", "subtilis"), ("Bacillus", "coagulans"),
    ("Bacillus", "mesentericus"), ("Bacillus", "licheniformis"), ("Bacillus", "cereus"),
    ("Clostridium", "butyricum"), ("Escherichia", "coli"), ("Lactococcus", "lactis"),
    ("Pediococcus", "acidilactici"),
}

# (genus, epithet) -> canonical (genus, species)
SPECIES_FIX = {
    ("Lactobacillus", "bulgaricus"): ("Lactobacillus", "delbrueckii"),
    ("Lactobacillus", "sporogenes"): ("Bacillus", "coagulans"),
    ("Bifidobacterium", "lactis"): ("Bifidobacterium", "animalis"),
    ("Bifidobacterium", "infantis"): ("Bifidobacterium", "longum"),
    ("Saccharomyces", "cerevisiae"): ("Saccharomyces", "boulardii"),  # S. cerevisiae var. boulardii
    ("Streptococcus", "faecium"): ("Enterococcus", "faecium"),
    ("Streptococcus", "faecalis"): ("Enterococcus", "faecalis"),
    ("Streptococcus", "salivarius"): ("Streptococcus", "thermophilus"),  # S. salivarius subsp. thermophilus
    ("Streptococcus", "lactis"): ("Lactococcus", "lactis"),
}

_LGG = re.compile(r"\b(?:LGG|L\.?\s*(?:strain\s+)?GG|Lactobacill\w*\s+(?:\w+\s+){0,3}?(?:strain\s+)?GG|"
                  r"(?:casei|rhamnosus)\s*,?\s+(?:subsp\.?\s+\w+\s+)?(?:strain\s+)?GG)\b", re.I)
_SF68 = re.compile(r"\bSF\s?68\b", re.I)               # Enterococcus faecium SF68 (Bioflorin)
_NISSLE = re.compile(r"\bNissle\b", re.I)              # Escherichia coli Nissle 1917 (Mutaflor)
_FULL = re.compile(r"\b(" + "|".join(GENUS_ALIASES) + r")\s+(?:(?:subsp|var|ssp)\.?\s+)?([a-z]{4,})", re.I)
_ABBR = re.compile(r"\b([A-Z])\.?\s+(?:(?:subsp|var|ssp)\.?\s+)?([a-z]{4,})\b")


def canonical_species(genus: str, epithet: str) -> str | None:
    g = GENUS_ALIASES.get(genus.lower())
    if g is None:
        return None
    key = (g, epithet.lower())
    key = SPECIES_FIX.get(key, key)
    if key in SPECIES:
        return f"{key[0]} {key[1]}"
    return None


def organisms_in_text(text: str) -> set[str]:
    """Species mentioned in free text, canonicalised. Genus-only mentions give 'Genus sp.'."""
    found: set[str] = set()
    if _LGG.search(text):
        found.add("Lactobacillus rhamnosus")
        text = _LGG.sub(" ", text)   # so "L. casei strain GG" does not also count as L. casei
    if _SF68.search(text):
        found.add("Enterococcus faecium")
    if _NISSLE.search(text):
        found.add("Escherichia coli")
    last_genus_by_initial: dict[str, str] = {}
    genus_only: set[str] = set()
    for m in _FULL.finditer(text):
        genus = GENUS_ALIASES[m.group(1).lower()]
        last_genus_by_initial[genus[0]] = genus
        sp = canonical_species(genus, m.group(2))
        if sp:
            found.add(sp)
        else:
            genus_only.add(genus)
    # Abbreviated forms like "L. reuteri" or "S boulardii" resolve to the genus last spelled
    # out with that initial; fall back to the usual genus for that letter.
    # out with that initial, then to any genus with that initial that knows the epithet
    # ("B. clausii" is Bacillus, "E coli" is Escherichia).
    canon_genera = sorted(set(GENUS_ALIASES.values()))
    for m in _ABBR.finditer(text):
        initial, epithet = m.group(1), m.group(2)
        candidates = [last_genus_by_initial[initial]] if initial in last_genus_by_initial else []
        candidates += [g for g in canon_genera if g[0] == initial and g not in candidates]
        for genus in candidates:
            sp = canonical_species(genus, epithet)
            if sp:
                found.add(sp)
                break
    for g in genus_only:
        if not any(s.startswith(g + " ") for s in found):
            found.add(f"{g} sp.")
    return found


def canonical_organisms(names: list[str]) -> set[str]:
    """Canonicalise a list of organism names returned by the model."""
    out: set[str] = set()
    for name in names:
        out |= organisms_in_text(name)
    return out


def genera(species: set[str]) -> set[str]:
    return {s.split()[0] for s in species}


COUNTRY_ALIASES = {
    "usa": "United States", "us": "United States", "u.s.": "United States", "u.s.a.": "United States",
    "united states of america": "United States", "america": "United States",
    "uk": "United Kingdom", "england": "United Kingdom", "great britain": "United Kingdom",
    "korea": "South Korea", "republic of korea": "South Korea", "korea, republic of": "South Korea",
    "viet nam": "Vietnam", "iran, islamic republic of": "Iran", "islamic republic of iran": "Iran",
    "russian federation": "Russia", "the netherlands": "Netherlands", "holland": "Netherlands",
    "people's republic of china": "China", "pr china": "China", "taiwan, china": "Taiwan",
    "turkiye": "Turkey", "türkiye": "Turkey",
}


def canonical_country(name: str) -> str:
    n = re.sub(r"\s+", " ", name.replace("‐", "-")).strip().strip(".")
    return COUNTRY_ALIASES.get(n.lower(), n.title() if n.islower() else n)


def split_countries(text: str) -> set[str]:
    parts = re.split(r",|;|/|\band\b", text)
    return {canonical_country(p) for p in parts if p.strip()}
