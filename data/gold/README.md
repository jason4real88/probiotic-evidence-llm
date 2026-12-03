# Gold-standard tables

Derived from: Collinson S, Deans A, Padua-Zamora A, Gregorio GV, Li C, Dans LF, Allen SJ.
*Probiotics for treating acute infectious diarrhoea.* Cochrane Database of Systematic Reviews
2020, Issue 12, CD003048. doi:10.1002/14651858.CD003048.pub4 (PMC8166250), published under
[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/).

`probevid gold` downloads the review from PMC and writes these files. They hold only facts
taken from it, not its text:

| File | Contents |
|---|---|
| `included_studies.csv` | 82 included trials: study ID, PubMed/PMC IDs, country, mortality stratum, probiotic species (canonicalised), and the six Cochrane risk-of-bias judgements |
| `excluded_studies.csv` | 92 excluded studies with the review's stated reason for exclusion |
| `pooled_targets.csv` | Every row of the review's "Data and analyses" tables: number of studies and participants, effect estimate and 95% CI |

Organism names come from a regular-expression parse of each trial's "Interventions" cell
(see `src/probevid/normalize.py`); one study whose product names are translated is set by hand
in `gold.py` (`ORGANISM_OVERRIDES`). Three multi-site trials that name regions rather than
countries are recorded as `multinational` and left out of the country-accuracy metric.
