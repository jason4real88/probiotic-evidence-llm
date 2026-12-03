"""Run the R script on synthetic effects (skipped when R or metafor is not installed)."""
import csv
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
RSCRIPT = shutil.which("Rscript")


def has_metafor() -> bool:
    if not RSCRIPT:
        return False
    r = subprocess.run([RSCRIPT, "-e", "quit(status = !requireNamespace('metafor', quietly = TRUE))"],
                       capture_output=True)
    return r.returncode == 0


@pytest.mark.skipif(not has_metafor(), reason="R with metafor not available")
def test_meta_analysis_script(tmp_path):
    gold = tmp_path / "gold"
    gold.mkdir()
    with open(gold / "pooled_targets.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["analysis", "title", "n_studies", "n_participants", "method", "estimate", "ci_low", "ci_high"])
        w.writerow(["1.1", "Diarrhoea lasting >= 48 hours", 3, 600, "RR", 0.64, 0.52, 0.79])
        w.writerow(["1.2", "Mean duration", 3, 600, "MD", -21.29, -26.88, -15.71])
    with open(tmp_path / "effect_binary.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["study_id", "model", "ev_pro", "n_pro", "ev_ctl", "n_ctl", "verified"])
        w.writerows([["A", "m", 10, 100, 20, 100, 1], ["B", "m", 15, 80, 25, 80, 1], ["C", "m", 5, 50, 9, 50, 0]])
    with open(tmp_path / "effect_continuous.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["study_id", "model", "m_pro", "sd_pro", "n_pro", "m_ctl", "sd_ctl", "n_ctl",
                    "approximated", "verified"])
        w.writerows([["A", "m", 60, 30, 100, 80, 35, 100, 0, 1], ["B", "m", 50, 25, 80, 75, 30, 80, 0, 1],
                     ["C", "m", 70, 40, 50, 85, 40, 50, 1, 1]])
    r = subprocess.run([RSCRIPT, str(ROOT / "analysis" / "meta_analysis.R"), str(tmp_path), str(gold)],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr
    rows = list(csv.DictReader(open(tmp_path / "meta_analysis.csv")))
    dl = {(x["outcome"], x["subset"]): x for x in rows if x["method"] == "DL"}
    rr = dl[("diarrhoea_48h_RR", "verified")]
    assert int(rr["k"]) == 2 and 0.4 < float(rr["estimate"]) < 0.8 and float(rr["cochrane_estimate"]) == 0.64
    assert int(dl[("diarrhoea_48h_RR", "all")]["k"]) == 3
    md = dl[("duration_hours_MD", "verified")]
    assert int(md["k"]) == 2 and -30 < float(md["estimate"]) < -15
    assert int(dl[("duration_hours_MD", "verified_incl_approx")]["k"]) == 3
    assert (tmp_path / "forest_rr.png").exists() and (tmp_path / "forest_md.png").exists()
