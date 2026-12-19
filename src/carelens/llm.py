"""Model backends for CareLens.

Two interchangeable backends, same interface:

* ``LocalPlanner`` (default) — a deterministic, rule-based stand-in model
  that runs anywhere with zero setup and $0 cost, so the project is fully
  reproducible offline. Token counts are estimated from the exact payload
  (chars / 4, the standard rough heuristic) and labelled as estimates.
* ``OllamaBackend`` — a real open-weight model served by a local Ollama
  instance (set ``OLLAMA_MODEL``, e.g. ``qwen2.5:7b``). Token counts are
  the real ``prompt_eval_count`` / ``eval_count`` from Ollama.

Both return the same ``ChatResult`` shape the agent loop consumes.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field

from . import data_tools
from .tracing import dumps

PAYERS = ["Aetna", "Cigna", "UnitedHealthcare", "BlueCross", "MedicareAdv"]


def estimate_tokens(text: str) -> int:
    return max(1, round(len(text) / 4))


@dataclass
class ToolCallRequest:
    id: str
    name: str
    arguments: dict


@dataclass
class ChatResult:
    text: str | None
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    response_id: str = ""
    response_model: str = ""
    finish_reason: str = "stop"


def _tool_results(messages: list[dict]) -> list[tuple[str, dict]]:
    """(tool name, parsed result) pairs already present in the history."""
    calls: dict[str, str] = {}
    found: list[tuple[str, dict]] = []
    for msg in messages:
        for part in msg.get("parts", []):
            if part.get("type") == "tool_call":
                calls[part["id"]] = part["name"]
            elif part.get("type") == "tool_call_response":
                try:
                    found.append((calls.get(part["id"], "?"), json.loads(part["result"])))
                except Exception:
                    pass
    return found


def _question(messages: list[dict]) -> str:
    for msg in messages:
        if msg.get("role") == "user":
            for part in msg.get("parts", []):
                if part.get("type") == "text":
                    return part["text"]
    return ""


class LocalPlanner:
    """Deterministic planner. ``mode`` changes its habits, on purpose:

    legacy    — one tool call per turn, a redundant dataset_overview
                "double-check" before answering, and it asks
                aggregate_costs for group_by="provider_name" (not a valid
                grouping) so the first provider question produces a real
                tool error the agent then has to recover from.
    optimized — batches independent calls in one turn, valid arguments,
                no redundant verification call.
    """

    name = "carelens-planner-1"
    provider = "local"

    def __init__(self, mode: str = "optimized"):
        self.mode = mode

    # -- planning ---------------------------------------------------------
    def _plan(self, question: str) -> list[tuple[str, dict]]:
        q = question.lower()
        calls: list[tuple[str, dict]] = [("dataset_overview", {})]
        payer = next((p for p in PAYERS if p.lower() in q), None)
        if "denial" in q or "denied" in q:
            args: dict = {}
            if payer:
                args["payer"] = payer
            if "imaging" in q:
                args["service_line"] = "Imaging"
            calls.append(("denial_rate", args))
        elif "top" in q and "provider" in q:
            calls.append(("top_providers", {"n": 3, "by": "billed"}))
        elif "service line" in q or "service_line" in q:
            calls.append(("aggregate_costs", {"group_by": "service_line"}))
        elif "provider" in q:
            group_by = "provider_name" if self.mode == "legacy" else "provider"
            calls.append(("aggregate_costs", {"group_by": group_by}))
        elif "payer" in q or "insurer" in q:
            args = {"group_by": "payer"}
            calls.append(("aggregate_costs", args))
        if self.mode == "legacy":
            calls.append(("dataset_overview", {}))  # redundant "double-check"
        return calls

    # -- answering --------------------------------------------------------
    def _answer(self, question: str, results: list[tuple[str, dict]]) -> str:
        by_tool: dict[str, list[dict]] = {}
        for name, payload in results:
            if isinstance(payload, dict) and "error" not in payload:
                by_tool.setdefault(name, []).append(payload)
        q = question.lower()
        if "denial" in q or "denied" in q:
            d = by_tool["denial_rate"][-1]
            if d.get("no_matching_claims") or d.get("denial_rate_pct") is None:
                # Same honesty rule as the system prompt: an empty
                # result gets a plain statement, never a numeric rate.
                f = d["filter"]
                scope = ", ".join(
                    f"{k}={v}" for k, v in f.items() if v
                ) or "the given filters"
                return (
                    f"No claims match the filters ({scope}), so no "
                    f"denial rate can be computed."
                )
            scope = d["filter"].get("payer") or d["filter"].get("service_line") or "all payers"
            return (
                f"The denial rate for {scope} is {d['denial_rate_pct']}% "
                f"({d['denied']} of {d['claims_considered']} claims denied)."
            )
        if "top" in q and "provider" in q:
            top = by_tool["top_providers"][-1]
            lines = [
                f"{i}. {name} — ${vals['billed']:,.2f} billed across {vals['claims']} claims"
                for i, (name, vals) in enumerate(top.items(), 1)
            ]
            return "Top providers by billed amount:\n" + "\n".join(lines)
        agg = by_tool.get("aggregate_costs")
        if agg:
            table = agg[-1]
            best = max(table.items(), key=lambda kv: kv[1]["billed"])
            lines = [
                f"- {name}: ${vals['billed']:,.2f} billed, ${vals['paid']:,.2f} paid ({vals['claims']} claims)"
                for name, vals in table.items()
            ]
            return (
                "Breakdown:\n" + "\n".join(lines)
                + f"\nHighest billed: {best[0]} at ${best[1]['billed']:,.2f}."
            )
        ov = by_tool["dataset_overview"][-1]
        n_providers = len(ov["providers"]) if "providers" in ov else ov["n_providers"]
        n_payers = len(ov["payers"]) if "payers" in ov else ov["n_payers"]
        return (
            f"The dataset holds {ov['row_count']} claims from "
            f"{ov['date_range'][0]} to {ov['date_range'][1]} across "
            f"{n_providers} providers and {n_payers} payers."
        )

    # -- chat -------------------------------------------------------------
    def chat(self, messages: list[dict], tool_defs: list[dict]) -> ChatResult:
        started = time.perf_counter()
        question = _question(messages)
        results = _tool_results(messages)
        # Errored calls do NOT count as completed — the planner retries
        # them (with corrected arguments, see below).
        successful = [
            (name, payload) for name, payload in results
            if not (isinstance(payload, dict) and "error" in payload)
        ]
        errors = {
            name: payload["error"] for name, payload in results
            if isinstance(payload, dict) and "error" in payload
        }
        plan = self._plan(question)
        remaining: list[tuple[str, dict]] = []
        used = [name for name, _ in successful]
        for name, args in plan:
            if name in used:
                used.remove(name)
                continue
            args = dict(args)
            if name in errors and name == "aggregate_costs":
                # Recover from the earlier failure: fall back to a valid
                # grouping instead of repeating the invalid argument.
                if args.get("group_by") not in data_tools.VALID_GROUPINGS:
                    args["group_by"] = "provider"
            remaining.append((name, args))

        input_tokens = estimate_tokens(dumps(messages) + dumps(tool_defs))
        if remaining:
            batch = remaining if self.mode == "optimized" else remaining[:1]
            calls = [
                ToolCallRequest(id=f"call_{uuid.uuid4().hex[:8]}", name=name, arguments=args)
                for name, args in batch
            ]
            output_tokens = estimate_tokens(dumps([c.__dict__ for c in calls]))
            # Simulated latency for the local stand-in model, scaled gently
            # with payload size so trace waterfalls stay readable.
            time.sleep(min(0.05 + input_tokens / 20000.0, 0.45))
            return ChatResult(
                text=None,
                tool_calls=calls,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                response_id=f"local-{uuid.uuid4().hex[:12]}",
                response_model=self.name,
                finish_reason="tool_calls",
            )
        answer = self._answer(question, results)
        time.sleep(min(0.05 + input_tokens / 25000.0, 0.4))
        return ChatResult(
            text=answer,
            input_tokens=input_tokens,
            output_tokens=estimate_tokens(answer),
            response_id=f"local-{uuid.uuid4().hex[:12]}",
            response_model=self.name,
            finish_reason="stop",
        )


class OllamaBackend:
    """Real local model via Ollama's /api/chat (stdlib only)."""

    provider = "ollama"

    def __init__(self, model: str | None = None, host: str | None = None):
        self.name = model or os.environ.get("OLLAMA_MODEL", "qwen2.5:7b")
        self.host = (host or os.environ.get("OLLAMA_HOST", "http://localhost:11434")).rstrip("/")

    def _convert(self, messages: list[dict]) -> list[dict]:
        out = []
        for msg in messages:
            texts, calls = [], []
            for part in msg.get("parts", []):
                if part.get("type") == "text":
                    texts.append(part["text"])
                elif part.get("type") == "tool_call":
                    calls.append({
                        "function": {"name": part["name"], "arguments": part["arguments"]}
                    })
                elif part.get("type") == "tool_call_response":
                    out.append({"role": "tool", "content": part["result"]})
            entry: dict = {"role": msg["role"], "content": "\n".join(texts)}
            if calls:
                entry["tool_calls"] = calls
            if entry["content"] or calls:
                out.append(entry)
        return out

    def chat(self, messages: list[dict], tool_defs: list[dict]) -> ChatResult:
        tools = [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": {
                        "type": "object",
                        "properties": {
                            # The harness's parameter values are hint strings
                            # ("provider|payer|...", "optional", ...). Keep
                            # them as the property description so the model
                            # can see the allowed values instead of guessing.
                            k: {"type": "string", "description": str(v)}
                            for k, v in t["parameters"].items()
                        },
                    },
                },
            }
            for t in tool_defs
        ]
        body = json.dumps({
            "model": self.name,
            "messages": self._convert(messages),
            "tools": tools,
            "stream": False,
        }).encode()
        req = urllib.request.Request(
            f"{self.host}/api/chat", data=body,
            headers={"Content-Type": "application/json"},
        )
        try:
            # Generous timeout: the first call also loads the model into
            # memory, and CPU-only inference on a laptop is slow.
            with urllib.request.urlopen(req, timeout=300) as resp:
                payload = json.loads(resp.read())
        except urllib.error.URLError as exc:
            raise RuntimeError(
                f"Could not reach Ollama at {self.host} ({exc}). "
                "Is Ollama running, and has the model been pulled? "
                f"Try: ollama pull {self.name}"
            ) from exc
        msg = payload.get("message", {})
        calls = []
        for tc in msg.get("tool_calls", []):
            arguments = tc["function"].get("arguments", {})
            if isinstance(arguments, str):
                # Some Ollama versions / models return the arguments as a
                # JSON string instead of an object; normalise, otherwise
                # the tool call fails with a TypeError downstream.
                try:
                    arguments = json.loads(arguments)
                except Exception:
                    arguments = {}
            calls.append(
                ToolCallRequest(
                    id=f"call_{uuid.uuid4().hex[:8]}",
                    name=tc["function"]["name"],
                    arguments=arguments,
                )
            )
        return ChatResult(
            text=msg.get("content") or None,
            tool_calls=calls,
            input_tokens=int(payload.get("prompt_eval_count", 0)),
            output_tokens=int(payload.get("eval_count", 0)),
            response_id=f"ollama-{uuid.uuid4().hex[:12]}",
            response_model=self.name,
            finish_reason="tool_calls" if calls else "stop",
        )


def make_backend(mode: str):
    """OLLAMA_MODEL set -> real model; otherwise the local planner."""
    if os.environ.get("OLLAMA_MODEL"):
        return OllamaBackend()
    return LocalPlanner(mode=mode)
