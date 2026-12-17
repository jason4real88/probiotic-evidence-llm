# Probiotic Evidence LLM

**[Interactive explorer](https://jason4real88.github.io/probiotic-evidence-llm/)**: browse every screening and eligibility decision against Cochrane, and recompute the meta-analysis in your browser (leave trials out, switch DerSimonian–Laird and REML).

An LLM-assisted systematic review and meta-analysis of probiotics for acute infectious diarrhoea, **scored stage by stage against a published Cochrane review**. The pipeline:

1. searches PubMed;
2. has Claude screen 3,328 abstracts, make final eligibility decisions, and extract trial data with verbatim evidence quotes;
3. pools the extracted outcomes in R with `metafor`.

Comparing each stage with the Cochrane review gives it an accuracy you can measure.

```
probevid search            # PubMed query -> SQLite
probevid run screen_ta     # Claude title/abstract screening (Message Batches)
probevid run eligibility   # final include/exclude on included + excluded trials
probevid run extract       # arms, outcomes, risk of bias, with quote verification
probevid evaluate          # every stage vs the Cochrane review
probevid export && Rscript analysis/meta_analysis.R
python analysis/build_site.py   # data files for the explorer in docs/ (GitHub Pages)
```

## Results

**One full run on Claude Haiku 5.5:**
- 3,510 requests, sent through Message Batches.
- 0 refusals and 0 errors.
- **$0.30 in total**, summed from the logged token usage.

| Stage | Result (vs Cochrane) |
|---|---|
| PubMed search | All **64 of 64** included trials that have a PubMed ID found, among 3,328 records |
| Title/abstract screening | Only **215 of 3,328 records (6.5%)** go forward to full text: **sensitivity 96.9%** (62/64 included trials kept), specificity 95.3%, work saved over sampling **0.90** |
| Final eligibility, 118 articles Cochrane read in full | Sensitivity 96.9% (62/64), specificity 55.6% (30/54), Cohen's κ 0.54, counting "unsure" as include. Counting it as exclude: 82.8% / 79.6% |
| Extraction: probiotic species | Exact match with Cochrane's species list in **82.8%** of 64 trials (mean Jaccard 0.85) |
| Extraction: country | Named for 27 of 62 trials, **all 27 correct**. For the other 35 the abstract doesn't say, and the model left the field empty rather than guess |
| Evidence quotes | **100%** of quotes found verbatim in the source text |
| Risk of bias, 10 trials with open full text | Agreement / κ by domain: sequence generation 100% / 1.00; allocation concealment 70% / 0.47; blinding of participants 70% / 0.51; blinding of outcome assessment 80% / 0.68; attrition 60% / 0.11; selective reporting 20% / 0.00 |
| Risk of bias, 54 abstract-only trials | Mostly "unclear" (87–100% of judgements in five of six domains). Agreement with Cochrane, who read every full text, is low by design |

**Meta-analysis** (random effects, DerSimonian–Laird as in RevMan):

| Outcome | AI-extracted data | Cochrane 2020 |
|---|---|---|
| Mean duration of diarrhoea, verified exact data | **−23.4 h [−32.3, −14.5]**, 5 trials, 549 participants, I² 57% | −21.3 h [−26.9, −15.7], 56 trials, 9,138 participants |
| … plus trials converted from median/IQR | −18.7 h [−27.5, −9.9], 7 trials, 1,505 participants | |
| Diarrhoea lasting ≥ 48 h | RR 0.48 [0.33, 0.70], 2 trials, 127 participants | RR 0.64 [0.52, 0.79], 36 trials, 6,053 participants |

![Forest plot, mean duration of diarrhoea](results/forest_md.png)

The duration estimate built from 5 abstracts agrees with Cochrane's 56-trial estimate within its confidence interval. The binary outcome rests on 2 trials and shows only that the pipeline runs end to end.

**What the errors show** (full list in `results/eligibility_disagreements.csv`):

- **The only two trials missed at screening:** Bhatnagar 1998 and Boudraa 2001. They are also the only two missed at eligibility.
  - Both compare yogurt with milk.
  - The protocol excludes "yogurt or fermented foods whose organisms are not identified". The model applied that rule to these trials; Cochrane included them because the yogurt's organisms are named.
  - This is an ambiguity in the protocol wording, not random noise.
- **False includes at eligibility:**
  - 7 of the 24 are trials Cochrane excluded for having no non-probiotic arm: they compared two probiotics, or a probiotic with an antibiotic.
  - Several others turn on details only the full text holds, such as "no usable outcome data" or "responders analysed only".
- **"Unsure" decisions:** 22 in total. 12 are articles with no abstract and 14 were published before 2000. 9 of the 22 are trials Cochrane included, so sending "unsure" forward is what keeps sensitivity high.
- **Dinleyici 2015a:** the abstract reports both an SD and a 95% CI. The model chose the CI, and with no per-arm n it can't be converted, so the trial drops out of the duration analysis. This is a real extraction miss, and the prompt could ask for the SD first.

## Gold standard

Collinson et al., *Probiotics for treating acute infectious diarrhoea*, Cochrane Database Syst Rev 2020;12:CD003048 (open access, CC BY-NC 4.0). `probevid gold` parses the review's JATS XML into:

- **82 included and 92 excluded studies**, with their PubMed IDs. The excluded studies are hard negatives: each passed Cochrane's own abstract screen and was rejected only at full text, with a stated reason.
- **Per-study characteristics:** country, probiotic species, and the six Cochrane risk-of-bias judgements (RoB 1).
- **66 pooled results** from the review's analysis tables.

The search stops on 17 Dec 2019, the date of the review's own search.

## Pipeline

```
PubMed esearch/efetch ──► SQLite (records, gold, llm_calls, screening, extraction, effects)
        │                                   ▲
        ▼                                   │ every call logged with tokens + cost
Claude: title/abstract screen ──► eligibility (abstract + PMC full text) ──► extraction
        include / exclude / unsure            include / exclude + reason        arms, outcomes, RoB,
                                                                                verbatim quotes
                                                                                      │
                               quote verification + Cochrane Handbook conversions ◄───┘
                                                      │
                                         metafor (DerSimonian–Laird, as in RevMan) ──► pooled vs Cochrane
```

## Design choices

- **Structured outputs on any Claude model.**
  - Every task returns JSON that is validated against a Pydantic schema (`output_config.format`).
  - The schemas stay inside the API's limits on nullable and optional fields.
  - Enum values are compared case-insensitively, because the API doesn't guarantee their casing.
  - Effort is set per task: `low` for screening, `medium` for eligibility, `high` for extraction.
  - The default model is `claude-opus-5-5`. The results above come from `--model claude-haiku-5-5`. A full Opus run is estimated at about $31 (`probevid estimate`).
- **Message Batches + prompt caching.**
  - Bulk work runs as batches, at half price.
  - The review protocol is the system prompt and the cached prefix. In the screening batch, 4.4M input tokens were read from cache and 2.3M were not.
  - Each call's usage and cost is stored in `llm_calls`, and the `v_cost` view totals them by task.
- **Refusals and failures are recorded as data, not crashes.** Each call is stored as succeeded, refused (with `stop_details`), invalid output, errored or expired. A sync path with server-side refusal fallback exists for smoke tests and retries. `probevid run` shows a cost estimate and sends nothing until you add `--yes`.
- **"Unsure" goes forward.** At the abstract stage, missing an eligible trial costs more than reading one extra full text.
- **Every number must be traceable to the source.**
  - The model must quote, per arm, the sentences that hold its numbers.
  - `extract.py` checks that each quote appears verbatim in the source text, then that each reported number appears in a verified quote.
  - Effects that fail are flagged and left out of the primary analysis.
  - `probevid rescore` re-runs these checks on stored outputs with no API calls.
- **Analysis follows the Cochrane Handbook.**
  - Multi-arm trials pool their probiotic arms with the combining-groups formula.
  - SE and 95% CI are converted to SD.
  - Median/IQR and median/range are converted with Wan (2014) and Hozo (2005), and flagged as approximated.
  - Pooling uses DerSimonian–Laird, with REML as a sensitivity analysis.
- **SQL is the evaluation layer.** Gold labels, model decisions and costs all live in SQLite. The metrics come from views (`v_screen_eval`, `v_eligibility_eval`, `v_cost`).

## Limitations

- **The search was tuned on this review.** The first query found 60 of 64 included trials. The yogurt, *E. faecium* SF68, enteritis and comparative-design terms were added after reading the four misses, so recall on a new question would be lower.
- **Little open full text.** Only 10 of the 64 included trials (and 5 of the excluded) have open-access full text in PMC. That limits risk-of-bias assessment, and only 7 trials gave usable duration data and 2 gave ≥ 48 h counts. Cochrane's authors had every full text, translations, and some unpublished data.
- **Per-trial outcome counts can't be checked directly.** The review publishes them only inside forest-plot images. Extracted numbers are checked by quote verification and through the pooled comparison above.
- **18 of 82 included trials have no PubMed ID** in the review, so they are outside every stage.
- **One model, one run.** The results come from Claude Haiku 5.5 only. Larger models, and run-to-run variation, have not been measured yet.
- **The gold standard is expert judgement, not ground truth.** The disagreements are written out for reading, not just counted.

## Setup

```bash
python -m venv .venv && .venv/bin/pip install -e ".[dev]"
Rscript -e 'install.packages("metafor")'
export ANTHROPIC_API_KEY=...        # only needed for `probevid run`
probevid gold && probevid search && probevid fulltext
pytest -q                           # offline tests; the R test runs when metafor is installed
```

NCBI requests identify the tool (`tool=probiotic-evidence-llm`) and stay under 3 requests per second. Set `NCBI_API_KEY` to go faster.

## Data and licence

- Code: MIT.
- `data/gold/`: facts derived from the Cochrane review (CC BY-NC 4.0); see `data/gold/README.md`.
- `results/`: metrics, study-level effects and plots from the Haiku run.
- Downloaded article text, the SQLite store and batch files stay in the git-ignored `data/work/`.
