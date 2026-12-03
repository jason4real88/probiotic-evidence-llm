"""Store -> SQL views -> metrics, end to end on an in-memory database."""
import pytest

from probevid import db
from probevid.cli import store, task_items
from probevid.evaluate import binary_metrics, cohen_kappa, eligibility_eval, screening_eval
from probevid.schemas import ScreeningDecision

MODEL = "claude-opus-5-5"


def dec(d, reason="none"):
    return ScreeningDecision(decision=d, reason=reason, confidence="high", rationale="x")


@pytest.fixture
def con():
    con = db.connect(":memory:")
    rows = [dict(pmid=p, title=f"t{p}", abstract="a", journal="", year=2000, language="eng",
                 pub_types="Journal Article", doi="", pmcid="") for p in ("1", "2", "3", "4", "5", "6")]
    db.upsert_records(con, rows[:5], in_search=True)
    db.upsert_records(con, rows[5:], in_search=False)       # gold record the search missed
    db.load_gold(con,
                 included=[{"study_id": "A 2001", "pmids": "1"}, {"study_id": "B 2002", "pmids": "2;6"}],
                 excluded=[{"study_id": "C 2003", "pmids": "3"}])
    return con


def test_task_items(con):
    assert [i for i, _ in task_items(con, "screen_ta")] == ["1", "2", "3", "4", "5"]
    elig = dict(task_items(con, "eligibility"))
    assert set(elig) == {"1", "2", "3"}                      # one report per gold study
    assert [i for i, _ in task_items(con, "extract")] == ["A 2001", "B 2002"]


def test_screening_metrics(con):
    store(con, "screen_ta", MODEL, {"1": dec("include"), "2": dec("unsure"), "3": dec("include"),
                                    "4": dec("exclude", "prevention_trial"), "5": dec("exclude", "not_randomized")})
    m = screening_eval(con, MODEL)
    assert (m["tp"], m["fp"], m["fn"], m["tn"]) == (2, 1, 0, 2)
    assert m["sensitivity"] == 1.0 and m["studies_found"] == 2 and m["missed_studies"] == []
    assert m["wss"] == pytest.approx(2 / 5)


def test_eligibility_metrics(con, tmp_path):
    store(con, "eligibility", MODEL, {"1": dec("include"), "2": dec("exclude", "no_valid_control"),
                                      "3": dec("exclude", "no_valid_control")})
    m = eligibility_eval(con, MODEL, tmp_path / "dis.csv")
    assert (m["tp"], m["fn"], m["tn"]) == (1, 1, 1)
    assert "B 2002" in (tmp_path / "dis.csv").read_text()


def test_metric_helpers():
    m = binary_metrics([(1, 1), (1, 0), (0, 0), (0, 0)])
    assert m["sensitivity"] == 1.0 and m["specificity"] == pytest.approx(2 / 3) and m["precision"] == 0.5
    assert cohen_kappa(list("aabb"), list("aabb")) == 1.0
    assert cohen_kappa(list("abab"), list("aabb")) == pytest.approx(0.0)
