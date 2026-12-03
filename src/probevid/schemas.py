"""Output schemas for each LLM task.

Every field is required (structured outputs allow at most 24 optional and 16 nullable
fields per request), and enum values are lower-cased before validation because the API
does not guarantee their capitalisation.
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict


def _lower(v):
    return v.lower().strip() if isinstance(v, str) else v


def Choice(*values: str):  # noqa: N802 - reads like a type
    return Annotated[Literal[values], BeforeValidator(_lower)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- screening / eligibility

ExclusionReason = Choice(
    "none",
    "not_randomized",                # quasi-randomised, observational, single arm, crossover of healthy people
    "not_acute_infectious_diarrhoea",  # persistent/chronic, antibiotic-associated, non-infectious, IBS, NEC
    "prevention_trial",              # probiotic given to prevent diarrhoea in people without it
    "no_specified_probiotic",        # yogurt/fermented food without named organisms, killed bacteria, synbiotic only
    "no_valid_control",              # no placebo/no-probiotic arm, or co-treatments differ between arms
    "no_clinical_outcome",           # only virus shedding, immune markers, etc.
    "not_primary_research",          # review, meta-analysis, commentary, protocol
    "other",
)


class ScreeningDecision(_Strict):
    decision: Choice("include", "exclude", "unsure")
    reason: ExclusionReason
    confidence: Choice("high", "medium", "low")
    rationale: str


# ---------------------------------------------------------------- data extraction

class Arm(_Strict):
    label: str
    role: Choice("probiotic", "control")
    organisms: list[str]
    n_randomized: int | None
    # Diarrhoea lasting >= 48 hours after randomisation (still having diarrhoea at 48 h).
    d48_events: int | None
    d48_total: int | None
    # Duration of diarrhoea from randomisation / start of treatment.
    dur_center: float | None
    dur_center_type: Choice("mean", "median", "not_reported")
    dur_dispersion_type: Choice("sd", "se", "ci95", "iqr", "range", "not_reported")
    dur_dispersion: float | None        # the SD or SE value
    dur_low: float | None               # lower bound when the dispersion is an interval
    dur_high: float | None              # upper bound when the dispersion is an interval
    dur_n: int | None
    dur_unit: Choice("hours", "days", "not_reported")
    quotes: list[str]                   # verbatim sentences or table rows holding the numbers above


class RobItem(_Strict):
    judgement: Choice("low", "high", "unclear")
    support: str                        # verbatim quote, or "not reported"


class RiskOfBias(_Strict):
    sequence_generation: RobItem
    allocation_concealment: RobItem
    blinding_participants: RobItem
    blinding_outcome: RobItem
    incomplete_outcome_data: RobItem
    selective_reporting: RobItem


class StudyExtraction(_Strict):
    countries: list[str]
    setting: Choice("inpatient", "outpatient", "mixed", "not_reported")
    population: Choice("children", "adults", "both", "not_reported")
    blinding: Choice("double_blind", "single_blind", "open_label", "not_reported")
    arms: list[Arm]
    risk_of_bias: RiskOfBias
    notes: str


ROB_MAP = {  # schema field -> gold column
    "sequence_generation": "rob_sequence",
    "allocation_concealment": "rob_allocation",
    "blinding_participants": "rob_blinding_participants",
    "blinding_outcome": "rob_blinding_outcome",
    "incomplete_outcome_data": "rob_attrition",
    "selective_reporting": "rob_reporting",
}
