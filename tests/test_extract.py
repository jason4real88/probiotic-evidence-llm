import math

import pytest

from probevid.extract import check_arm, combine_groups, norm, numbers_in, quote_found, study_outcomes, to_mean_sd
from probevid.schemas import Arm, RiskOfBias, RobItem, StudyExtraction

SOURCE = (
    "Title: A randomized trial of LGG\nAbstract: RESULTS: Diarrhoea lasted 58.3 ± 27.6 h with LGG (n = 50) "
    "and 71.9 ± 35.8 h with placebo (n = 48). Diarrhoea beyond 48 h: 10/50 vs 20/48.\n"
    "Table 2 | Duration, h | 58.3 (27.6) | 71.9 (35.8)"
)


def arm(**kw) -> Arm:
    base = dict(label="LGG", role="probiotic", organisms=["Lactobacillus GG"], n_randomized=None,
                d48_events=None, d48_total=None, dur_center=None, dur_center_type="not_reported",
                dur_dispersion_type="not_reported", dur_dispersion=None, dur_low=None, dur_high=None,
                dur_n=None, dur_unit="not_reported", quotes=[])
    return Arm(**{**base, **kw})


def rob() -> RiskOfBias:
    item = RobItem(judgement="unclear", support="not reported")
    return RiskOfBias(**{k: item for k in RiskOfBias.model_fields})


def test_quote_matching_tolerates_whitespace_dashes_and_table_pipes():
    src = norm(SOURCE)
    assert quote_found("Diarrhoea lasted 58.3 ± 27.6 h  with LGG (n = 50)", src)
    assert quote_found("Duration, h 58.3 (27.6) 71.9 (35.8)", src)        # table row without pipes
    assert not quote_found("Diarrhoea lasted 48.3 ± 27.6 h", src)           # altered number
    assert not quote_found("LGG", src)                                      # too short to count


def test_numbers_in():
    assert {58.3, 27.6, 50.0, 10.0, 3.5} <= numbers_in("58.3 ± 27.6 h (n = 50), 10/50, 3,5 days")
    assert {37.0, 111.0} <= numbers_in("median (IQR) 60 hrs [37,111]")      # list, not 37.111
    assert 1200.0 in numbers_in("1,200 children")


def test_check_arm_flags_numbers_missing_from_quotes():
    good = arm(dur_center=58.3, dur_center_type="mean", dur_dispersion_type="sd", dur_dispersion=27.6,
               dur_n=50, dur_unit="hours", quotes=["Diarrhoea lasted 58.3 ± 27.6 h with LGG (n = 50)"])
    assert check_arm(good, norm(SOURCE)).ok
    bad = good.model_copy(update={"dur_dispersion": 29.0})
    assert check_arm(bad, norm(SOURCE)).unsupported == ["dur_dispersion"]
    invented = good.model_copy(update={"quotes": ["Diarrhoea lasted 58.3 ± 27.6 h in all 50 children"]})
    c = check_arm(invented, norm(SOURCE))
    assert c.quotes_found == 0 and not c.ok


@pytest.mark.parametrize("kw, expected", [
    (dict(dur_center=2.0, dur_center_type="mean", dur_dispersion_type="sd", dur_dispersion=1.0, dur_unit="days"),
     (48.0, 24.0, 25, False)),
    (dict(dur_center=50.0, dur_center_type="mean", dur_dispersion_type="se", dur_dispersion=2.0, dur_unit="hours"),
     (50.0, 10.0, 25, False)),
    (dict(dur_center=60.0, dur_center_type="median", dur_dispersion_type="iqr", dur_low=40.0, dur_high=80.0,
          dur_unit="hours"), (60.0, 40 / 1.35, 25, True)),
])
def test_to_mean_sd(kw, expected):
    got = to_mean_sd(arm(dur_n=25, **kw))
    assert got[:2] == pytest.approx(expected[:2]) and got[2:] == expected[2:]


def test_to_mean_sd_missing_pieces():
    assert to_mean_sd(arm(dur_center=50.0, dur_center_type="mean", dur_dispersion_type="not_reported",
                          dur_n=20, dur_unit="hours")) is None


def test_combine_groups_matches_pooling_raw_data():
    a = [1.0, 2.0, 3.0, 4.0]
    b = [6.0, 8.0, 10.0]
    def stats(x):
        m = sum(x) / len(x)
        return m, math.sqrt(sum((v - m) ** 2 for v in x) / (len(x) - 1)), len(x)
    m, s, n = combine_groups([stats(a), stats(b)])
    assert (m, s, n) == pytest.approx(stats(a + b))


def test_study_outcomes_multi_arm():
    pro1 = arm(label="LGG", d48_events=10, d48_total=50, dur_center=58.3, dur_center_type="mean",
               dur_dispersion_type="sd", dur_dispersion=27.6, dur_n=50, dur_unit="hours",
               quotes=["Diarrhoea lasted 58.3 ± 27.6 h with LGG (n = 50)", "Diarrhoea beyond 48 h: 10/50 vs 20/48"])
    ctl = arm(label="Placebo", role="control", organisms=[], d48_events=20, d48_total=48, dur_center=71.9,
              dur_center_type="mean", dur_dispersion_type="sd", dur_dispersion=35.8, dur_n=48, dur_unit="hours",
              quotes=["71.9 ± 35.8 h with placebo (n = 48)", "Diarrhoea beyond 48 h: 10/50 vs 20/48"])
    ex = StudyExtraction(countries=["India"], setting="inpatient", population="children", blinding="double_blind",
                         arms=[pro1, ctl], risk_of_bias=rob(), notes="")
    out = study_outcomes("Alpha 2001", ex, SOURCE)
    assert out["binary"] == {"study_id": "Alpha 2001", "ev_pro": 10, "n_pro": 50, "ev_ctl": 20, "n_ctl": 48,
                             "verified": True}
    c = out["continuous"]
    assert c["m_pro"] == pytest.approx(58.3) and c["n_ctl"] == 48 and c["verified"] and not c["approximated"]

    # A second probiotic arm whose numbers are not in the source: pooled, but not verified.
    pro2 = pro1.model_copy(update={"label": "LGG high dose", "d48_events": 5, "d48_total": 49,
                                   "quotes": ["5 of 49 children in the high-dose arm"]})
    ex2 = ex.model_copy(update={"arms": [pro1, pro2, ctl]})
    out2 = study_outcomes("Alpha 2001", ex2, SOURCE)
    assert out2["binary"]["ev_pro"] == 15 and out2["binary"]["n_pro"] == 99
    assert out2["binary"]["verified"] is False


def test_no_control_arm_gives_no_effect():
    ex = StudyExtraction(countries=[], setting="not_reported", population="children", blinding="open_label",
                         arms=[arm(), arm(label="B")], risk_of_bias=rob(), notes="")
    out = study_outcomes("X", ex, SOURCE)
    assert out["binary"] is None and out["continuous"] is None
