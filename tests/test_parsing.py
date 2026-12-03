from pathlib import Path

import pytest

from probevid.gold import load_review, parse_location, read_gold, write_gold
from probevid.normalize import canonical_country, organisms_in_text, split_countries
from probevid.pubmed import parse_pubmed_xml

FIX = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize("text, expected", [
    ("Lyophilized Lactobacillus casei, strain GG", {"Lactobacillus rhamnosus"}),
    ("LGG 10^10 CFU", {"Lactobacillus rhamnosus"}),
    ("Live L strain GG (ATCC 53103)", {"Lactobacillus rhamnosus"}),
    ("Lacticaseibacillus rhamnosus GG", {"Lactobacillus rhamnosus"}),
    ("Saccharomyces cerevisiae var. boulardii", {"Saccharomyces boulardii"}),
    ("S. boulardii and B. clausii", {"Saccharomyces boulardii", "Bacillus clausii"}),
    ("Enterococcus LAB SF68 (Bioflorin)", {"Enterococcus faecium"}),
    ("Live E coli strain Nissle 1917", {"Escherichia coli"}),
    ("Lactobacillus acidophilus and L. bulgaricus with Streptococcus thermophilus",
     {"Lactobacillus acidophilus", "Lactobacillus delbrueckii", "Streptococcus thermophilus"}),
    ("Bifidobacterium animalis subsp. lactis BB-12", {"Bifidobacterium animalis"}),
    ("Lactobacillus sporogenes", {"Bacillus coagulans"}),
    ("an unnamed Bifidobacterium preparation", {"Bifidobacterium sp."}),
    ("placebo powder", set()),
])
def test_organisms(text, expected):
    assert organisms_in_text(text) == expected


def test_countries():
    assert canonical_country("USA") == "United States"
    assert split_countries("Russia and Ukraine") == {"Russia", "Ukraine"}
    assert parse_location("Study location: India (high child and adult mortality)Cause of diarrhoea: x") == (
        "India", "high child and adult mortality")
    assert parse_location("Location: Thailand; low child and adult mortalityNutritional status: x") == (
        "Thailand", "low child and adult mortality")
    assert parse_location("Study locations: Europe, Egypt, Africa (variable mortality)")[0] == "multinational"


def test_review_parsing(tmp_path):
    review = load_review(FIX / "review_mini.xml")
    inc = {s.study_id: s for s in review.by_status("included")}
    assert set(inc) == {"Alpha 2001", "Beta-Gamma 1999"}            # unicode hyphen normalised
    a = inc["Alpha 2001"]
    assert a.pmids == ["1001"] and a.pmcids == ["PMC111"]
    assert a.country == "India" and a.organisms == {"Lactobacillus rhamnosus"}
    assert a.rob["rob_sequence"] == "low" and a.rob["rob_attrition"] == "high" and len(a.rob) == 6
    assert inc["Beta-Gamma 1999"].pmids == ["1002", "1003"]
    assert inc["Beta-Gamma 1999"].organisms == {"Saccharomyces boulardii", "Bacillus clausii"}
    (exc,) = review.by_status("excluded")
    assert exc.reason == "No non-probiotic group"
    t = {x.analysis: x for x in review.targets}
    assert (t["1.1"].estimate, t["1.1"].ci_low, t["1.1"].ci_high) == (0.70, 0.50, 0.98)
    assert t["1.2"].estimate == -20.0 and t["1.2"].n_participants == 300

    counts = write_gold(review, tmp_path)
    assert counts["included"] == 2 and counts["excluded"] == 1
    inc_rows, exc_rows = read_gold(tmp_path)
    assert inc_rows[0]["organisms"] == "Lactobacillus rhamnosus" and exc_rows[0]["pmids"] == "2001"


def test_pubmed_parsing():
    recs = {r.pmid: r for r in parse_pubmed_xml((FIX / "pubmed_mini.xml").read_text())}
    a = recs["1001"]
    assert a.title == "A randomized trial of Lactobacillus GG in acute diarrhoea"
    assert a.abstract.startswith("METHODS: Children were randomly assigned. RESULTS:")
    assert a.year == 2001 and a.pmcid == "PMC111" and "Randomized Controlled Trial" in a.pub_types
    b = recs["1002"]
    assert b.year == 1999 and b.abstract == "" and b.language == "fre"
    assert "(no abstract available)" in b.screening_text()
