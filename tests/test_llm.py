"""LLM layer, tested against a fake client: no network, no API key, no cost."""
import json
from types import SimpleNamespace as NS

import pytest

from probevid import db
from probevid.llm import TASKS, Runner, build_params, cost_usd, custom_id, estimate_cost, parse_message
from probevid.schemas import ScreeningDecision

OK = {"decision": "include", "reason": "none", "confidence": "high", "rationale": "RCT of LGG in acute diarrhoea."}


def usage(i=1000, o=500, cr=0, cw=0):
    return NS(input_tokens=i, output_tokens=o, cache_read_input_tokens=cr, cache_creation_input_tokens=cw)


def message(payload=OK, stop="end_turn", text=None, details=None):
    blocks = [NS(type="thinking", thinking=""), NS(type="text", text=text if text is not None else json.dumps(payload))]
    return NS(stop_reason=stop, content=blocks, usage=usage(), model="claude-opus-5-5", stop_details=details)


def test_build_params_shape():
    p = build_params(TASKS["screen_ta"], "Title: x", "claude-opus-5-5")
    assert p["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert p["output_config"]["effort"] == "low"
    schema = p["output_config"]["format"]["schema"]
    assert p["output_config"]["format"]["type"] == "json_schema"
    assert schema["additionalProperties"] is False and set(schema["required"]) == set(OK)
    assert "temperature" not in p and "thinking" not in p      # Opus 5.5: effort is the only control


def test_extraction_schema_within_structured_output_limits():
    schema = json.dumps(build_params(TASKS["extract"], "x", "claude-opus-5-5")["output_config"]["format"]["schema"])
    assert schema.count('"anyOf"') <= 16


def test_custom_id_is_api_safe():
    cid = custom_id("extract", "D'Apuzzo 1982")
    assert cid == "extract-D_Apuzzo_1982"
    assert len(custom_id("x", "a" * 100)) == 64


def test_cost_batch_is_half_price():
    u = usage(i=1_000_000, o=1_000_000, cr=1_000_000, cw=0)
    assert cost_usd(u, "claude-opus-5-5", batch=False) == pytest.approx(4 + 20 + 0.2)
    assert cost_usd(u, "claude-opus-5-5", batch=True) == pytest.approx((4 + 20 + 0.2) / 2)
    assert cost_usd(u, "unknown-model", batch=True) == 0.0


def test_parse_message_cases():
    assert parse_message(message(), ScreeningDecision).parsed.decision == "include"
    caps = parse_message(message({**OK, "decision": "Include", "confidence": "High"}), ScreeningDecision)
    assert caps.status == "succeeded" and caps.parsed.decision == "include"
    refused = parse_message(message(stop="refusal", details=NS(category="bio", explanation="x")), ScreeningDecision)
    assert refused.status == "refused" and refused.error.startswith("bio")
    assert parse_message(message(stop="max_tokens", text='{"decis'), ScreeningDecision).status == "invalid_output"
    assert parse_message(message({**OK, "decision": "maybe"}), ScreeningDecision).status == "invalid_output"


class FakeBatches:
    def __init__(self, results):
        self._results = results
        self.created = None

    def create(self, requests):
        self.created = requests
        return NS(id="msgbatch_test", processing_status="in_progress")

    def retrieve(self, batch_id):
        return NS(processing_status="ended", request_counts=NS(processing=0))

    def results(self, batch_id):
        return iter(self._results)


def test_batch_round_trip(tmp_path):
    con = db.connect(":memory:")
    results = [
        NS(custom_id="screen_ta-1001", result=NS(type="succeeded", message=message())),
        NS(custom_id="screen_ta-1002", result=NS(type="succeeded", message=message(stop="refusal"))),
        NS(custom_id="screen_ta-1003", result=NS(type="errored",
                                                 error=NS(error=NS(type="overloaded_error", message="busy")))),
        NS(custom_id="screen_ta-1004", result=NS(type="expired")),
    ]
    fake = FakeBatches(results)
    runner = Runner(con, client=NS(messages=NS(batches=fake)), batch_dir=tmp_path)
    items = [(p, f"Title: record {p}") for p in ("1001", "1002", "1003", "1004")]
    batch_id = runner.submit_batch(TASKS["screen_ta"], items)
    assert len(fake.created) == 4 and fake.created[0]["custom_id"] == "screen_ta-1001"
    assert con.execute("SELECT COUNT(*) FROM llm_calls WHERE status = 'submitted'").fetchone()[0] == 4

    parsed = runner.collect_batch(batch_id)
    assert list(parsed) == ["1001"]
    status = dict(con.execute("SELECT item_id, status FROM llm_calls").fetchall())
    assert status == {"1001": "succeeded", "1002": "refused", "1003": "errored", "1004": "expired"}
    cost = con.execute("SELECT SUM(cost_usd) FROM llm_calls").fetchone()[0]
    assert cost == pytest.approx(2 * (1000 * 4 + 500 * 20) / 1e6 / 2)   # two billed messages, batch price


def test_call_log_keeps_one_row_per_model():
    from probevid.llm import Outcome, log_call
    con = db.connect(":memory:")
    for model in ("claude-opus-5-5", "claude-haiku-5-5", "claude-haiku-5-5"):
        log_call(con, cid="screen_ta-1", task="screen_ta", item_id="1", model=model, mode="sync",
                 batch_id=None, outcome=Outcome("errored", error="x"))
    assert con.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] == 2


def test_estimate_cost_scales_with_items():
    one = estimate_cost(TASKS["screen_ta"], ["x" * 2000], "claude-opus-5-5")
    ten = estimate_cost(TASKS["screen_ta"], ["x" * 2000] * 10, "claude-opus-5-5")
    assert ten["usd"] == pytest.approx(10 * one["usd"], rel=0.05)
    assert estimate_cost(TASKS["screen_ta"], ["x"], "claude-haiku-5-5")["usd"] < one["usd"]
