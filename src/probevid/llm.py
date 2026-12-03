"""Claude calls: request building, Message Batches, sync fallback, cost accounting.

All structured outputs go through `output_config.format`; the Pydantic models in
`schemas.py` define the JSON schema (via `anthropic.transform_schema`) and validate the
reply. Every call, including refusals and malformed outputs, is logged to `llm_calls`.
"""
from __future__ import annotations

import json
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

import anthropic
from pydantic import BaseModel, ValidationError

from . import config, prompts
from .db import now
from .schemas import ScreeningDecision, StudyExtraction


@dataclass(frozen=True)
class Task:
    name: str
    system: str
    output_model: type[BaseModel]
    effort: str
    max_tokens: int


TASKS = {
    "screen_ta": Task("screen_ta", prompts.SCREEN_TITLE_ABSTRACT, ScreeningDecision, "low", 8000),
    "eligibility": Task("eligibility", prompts.ELIGIBILITY, ScreeningDecision, "medium", 16000),
    "extract": Task("extract", prompts.EXTRACT, StudyExtraction, "high", 32000),
}


def custom_id(task: str, item_id: str) -> str:
    """Batch custom_ids must match ^[a-zA-Z0-9_-]{1,64}$."""
    return f"{task}-{re.sub(r'[^A-Za-z0-9_-]', '_', item_id)}"[:64]


def build_params(task: Task, user_text: str, model: str) -> dict:
    return {
        "model": model,
        "max_tokens": task.max_tokens,
        # The protocol is identical for every request of a task, so it is the cached prefix.
        "system": [{"type": "text", "text": task.system, "cache_control": {"type": "ephemeral"}}],
        "messages": [{"role": "user", "content": user_text}],
        "output_config": {
            "effort": task.effort,
            "format": {"type": "json_schema", "schema": anthropic.transform_schema(task.output_model)},
        },
    }


def cost_usd(usage, model: str, batch: bool) -> float:
    price = config.PRICING.get(model)
    if price is None or usage is None:
        return 0.0
    total = (
        (usage.input_tokens or 0) * price["input"]
        + (usage.output_tokens or 0) * price["output"]
        + (getattr(usage, "cache_read_input_tokens", 0) or 0) * price["cache_read"]
        + (getattr(usage, "cache_creation_input_tokens", 0) or 0) * price["cache_write"]
    ) / 1e6
    return total * (config.BATCH_DISCOUNT if batch else 1.0)


@dataclass
class Outcome:
    status: str                  # succeeded | refused | invalid_output | errored | expired | canceled
    parsed: BaseModel | None = None
    stop_reason: str | None = None
    error: str | None = None


def parse_message(msg, output_model: type[BaseModel]) -> Outcome:
    if msg.stop_reason == "refusal":
        details = getattr(msg, "stop_details", None)
        why = f"{getattr(details, 'category', None)}: {getattr(details, 'explanation', '')}" if details else "refusal"
        return Outcome("refused", stop_reason="refusal", error=why)
    if msg.stop_reason == "max_tokens":
        return Outcome("invalid_output", stop_reason="max_tokens", error="hit max_tokens before finishing JSON")
    text = next((b.text for b in msg.content if b.type == "text"), None)
    if text is None:
        return Outcome("invalid_output", stop_reason=msg.stop_reason, error="no text block")
    try:
        return Outcome("succeeded", output_model.model_validate_json(text), stop_reason=msg.stop_reason)
    except ValidationError as e:
        return Outcome("invalid_output", stop_reason=msg.stop_reason, error=str(e)[:500])


def log_call(con: sqlite3.Connection, *, cid: str, task: str, item_id: str, model: str, mode: str,
             batch_id: str | None, outcome: Outcome, usage=None) -> None:
    con.execute(
        """INSERT OR REPLACE INTO llm_calls
           (custom_id, task, item_id, model, mode, batch_id, status, stop_reason, input_tokens, output_tokens,
            cache_read_tokens, cache_write_tokens, cost_usd, output_json, error, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            cid, task, item_id, model, mode, batch_id, outcome.status, outcome.stop_reason,
            getattr(usage, "input_tokens", 0) or 0, getattr(usage, "output_tokens", 0) or 0,
            getattr(usage, "cache_read_input_tokens", 0) or 0,
            getattr(usage, "cache_creation_input_tokens", 0) or 0,
            cost_usd(usage, model, batch=(mode == "batch")),
            outcome.parsed.model_dump_json() if outcome.parsed else None, outcome.error, now(),
        ),
    )


class Runner:
    def __init__(self, con: sqlite3.Connection, model: str = config.DEFAULT_MODEL,
                 client: anthropic.Anthropic | None = None, batch_dir: Path | None = None):
        self.con = con
        self.model = model
        self._client = client
        self.batch_dir = batch_dir or (config.WORK_DIR / "batches")

    @property
    def client(self) -> anthropic.Anthropic:
        if self._client is None:
            self._client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY
        return self._client

    # ------------------------------------------------------------------ batches
    def submit_batch(self, task: Task, items: list[tuple[str, str]]) -> str:
        from anthropic.types.message_create_params import MessageCreateParamsNonStreaming
        from anthropic.types.messages.batch_create_params import Request

        ids = {custom_id(task.name, item_id): item_id for item_id, _ in items}
        if len(ids) != len(items):
            raise ValueError("duplicate custom_ids after sanitising item ids")
        requests = [
            Request(custom_id=custom_id(task.name, item_id),
                    params=MessageCreateParamsNonStreaming(**build_params(task, text, self.model)))
            for item_id, text in items
        ]
        batch = self.client.messages.batches.create(requests=requests)
        self.batch_dir.mkdir(parents=True, exist_ok=True)
        (self.batch_dir / f"{batch.id}.json").write_text(
            json.dumps({"task": task.name, "model": self.model, "custom_ids": ids, "created_at": now()}, indent=1))
        for cid, item_id in ids.items():
            log_call(self.con, cid=cid, task=task.name, item_id=item_id, model=self.model, mode="batch",
                     batch_id=batch.id, outcome=Outcome("submitted"))
        self.con.commit()
        return batch.id

    def batch_status(self, batch_id: str):
        return self.client.messages.batches.retrieve(batch_id)

    def wait(self, batch_id: str, poll_seconds: int = 60) -> None:
        while (b := self.batch_status(batch_id)).processing_status != "ended":
            print(f"  {batch_id}: {b.processing_status}, processing={b.request_counts.processing}", flush=True)
            time.sleep(poll_seconds)

    def collect_batch(self, batch_id: str) -> dict[str, BaseModel]:
        meta = json.loads((self.batch_dir / f"{batch_id}.json").read_text())
        task = TASKS[meta["task"]]
        out: dict[str, BaseModel] = {}
        for res in self.client.messages.batches.results(batch_id):
            item_id = meta["custom_ids"].get(res.custom_id, res.custom_id)
            usage = None
            match res.result.type:
                case "succeeded":
                    msg = res.result.message
                    usage = msg.usage
                    outcome = parse_message(msg, task.output_model)
                case "errored":
                    outcome = Outcome("errored", error=f"{res.result.error.error.type}: {res.result.error.error.message}"[:500])
                case other:
                    outcome = Outcome(other)  # expired | canceled
            log_call(self.con, cid=res.custom_id, task=task.name, item_id=item_id, model=meta["model"],
                     mode="batch", batch_id=batch_id, outcome=outcome, usage=usage)
            if outcome.parsed is not None:
                out[item_id] = outcome.parsed
        self.con.commit()
        return out

    # ------------------------------------------------------------------ sync
    def run_sync(self, task: Task, item_id: str, text: str) -> BaseModel | None:
        """One streamed request with server-side refusal fallback. Used for smoke tests and retries."""
        params = build_params(task, text, self.model)
        cid = custom_id(task.name, item_id)
        try:
            with self.client.beta.messages.stream(
                **params, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            ) as stream:
                msg = stream.get_final_message()
        except anthropic.BadRequestError as e:
            outcome, usage = Outcome("errored", error=f"400: {e.message}"[:500]), None
        except anthropic.APIStatusError as e:
            outcome, usage = Outcome("errored", error=f"{e.status_code}: {e.message}"[:500]), None
        except anthropic.APIConnectionError as e:
            outcome, usage = Outcome("errored", error=f"connection: {e}"[:500]), None
        else:
            outcome, usage = parse_message(msg, task.output_model), msg.usage
            served_by = msg.model if msg.model in config.PRICING else self.model
            log_call(self.con, cid=cid, task=task.name, item_id=item_id, model=served_by, mode="sync",
                     batch_id=None, outcome=outcome, usage=usage)
            self.con.commit()
            return outcome.parsed
        log_call(self.con, cid=cid, task=task.name, item_id=item_id, model=self.model, mode="sync",
                 batch_id=None, outcome=outcome, usage=usage)
        self.con.commit()
        return None


def estimate_cost(task: Task, texts: list[str], model: str, batch: bool = True,
                  output_tokens_per_item: int | None = None, cache_hit_rate: float = 0.5) -> dict:
    """Rough pre-run estimate: ~4 characters per token, thinking + JSON output per item."""
    price = config.PRICING[model]
    out_per = output_tokens_per_item or {"low": 600, "medium": 1500, "high": 4000}[task.effort]
    sys_tok = len(task.system) / 4
    user_tok = sum(len(t) for t in texts) / 4
    n = len(texts)
    sys_cost = n * sys_tok * (cache_hit_rate * price["cache_read"] + (1 - cache_hit_rate) * price["cache_write"])
    total = (sys_cost + user_tok * price["input"] + n * out_per * price["output"]) / 1e6
    if batch:
        total *= config.BATCH_DISCOUNT
    return {"task": task.name, "model": model, "items": n, "input_tokens": int(n * sys_tok + user_tok),
            "output_tokens": n * out_per, "usd": round(total, 4)}
