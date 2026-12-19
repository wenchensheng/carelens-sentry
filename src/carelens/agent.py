"""CareLens agent loop.

One question = one Sentry trace:

    invoke_agent CareLens
    |-- chat <model>            (gen_ai.chat)
    |-- execute_tool <name>     (gen_ai.execute_tool)
    `-- ...

Two modes, same tools, same questions:

``legacy``    — the way the agent was first written: the full history
                (including raw tool JSON) is resent to the model on
                every call, tool calls run one at a time, nothing is
                cached, and the planner adds a redundant dataset_overview
                "double-check" before answering.
``optimized`` — what the traces argued for: tool results are summarised
                before they enter the context, independent tool calls
                in one turn run in parallel, and identical tool calls
                are served from a cache instead of re-executing.

Run ``scripts/run_benchmark.py`` to see both modes side by side.
"""

from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

import sentry_sdk

from . import data_tools
from .llm import ChatResult, ToolCallRequest, make_backend
from .tracing import (
    AGENT_NAME,
    dumps,
    message,
    set_conversation,
    text_part,
    tool_call_part,
    tool_result_part,
)

SYSTEM_PROMPT = (
    "You are CareLens, an analyst agent for a synthetic US healthcare "
    "claims dataset (600 fictional claims, no PHI). Answer questions "
    "about billed/paid amounts, providers, payers and denial rates. "
    "Use the provided tools for every number you cite; never invent "
    "figures. Keep answers short and concrete. "
    "If a tool result reports zero matching claims (claims_considered "
    "is 0, the rate is null, or it carries a no_matching_claims "
    "marker), state plainly that no claims match those filters: do "
    "not state a numeric rate for an empty result, and do not claim "
    "that no claims were denied."
)


@dataclass
class RunStats:
    mode: str
    chat_calls: int = 0
    tool_calls: int = 0
    tool_errors: int = 0
    cache_hits: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    wall_seconds: float = 0.0
    answer: str = ""


def summarize_result(name: str, payload) -> str:
    """Compact version of a tool result for the model context.

    Keeps every number a follow-up answer could cite, drops the bulk
    (long name lists, full-precision floats).
    """
    if isinstance(payload, dict) and name == "dataset_overview":
        slim = {
            "row_count": payload["row_count"],
            "n_providers": len(payload["providers"]),
            "n_payers": len(payload["payers"]),
            "service_lines": payload["service_lines"],
            "statuses": payload["statuses"],
            "date_range": payload["date_range"],
        }
        return dumps(slim)
    if isinstance(payload, dict):
        slim = {
            k: (
                {kk: {a: (round(b, 0) if isinstance(b, float) else b)
                       for a, b in vv.items()} if isinstance(vv, dict) else vv
                 for kk, vv in v.items()}
                if isinstance(v, dict) else v
            )
            for k, v in payload.items()
        }
        return dumps(slim)
    return dumps(payload)


class Agent:
    def __init__(self, mode: str = "optimized", backend=None):
        if mode not in ("legacy", "optimized"):
            raise ValueError("mode must be 'legacy' or 'optimized'")
        self.mode = mode
        self.backend = backend or make_backend(mode)
        self.cache: dict[str, str] = {}
        self.tool_defs = data_tools.tool_definitions()

    # -- one tool call, wrapped in a gen_ai.execute_tool span -------------
    def _execute_tool(self, call: ToolCallRequest, stats: RunStats) -> str:
        spec = data_tools.TOOLS[call.name]
        with sentry_sdk.start_span(
            name=f"execute_tool {call.name}",
            attributes={
                "sentry.op": "gen_ai.execute_tool",
                "gen_ai.operation.name": "execute_tool",
                "gen_ai.agent.name": AGENT_NAME,
                "gen_ai.tool.name": call.name,
                "gen_ai.tool.description": spec["description"],
                "gen_ai.tool.call.arguments": dumps(call.arguments),
            },
        ) as span:
            try:
                result = spec["fn"](**call.arguments)
                rendered = dumps(result)
                span.set_attribute("gen_ai.tool.call.result", rendered)
                return rendered
            except Exception as exc:  # tool errors are data, not crashes
                stats.tool_errors += 1
                rendered = dumps({"error": f"{type(exc).__name__}: {exc}"})
                span.set_attribute("gen_ai.tool.call.result", rendered)
                span.set_attribute("error.type", type(exc).__name__)
                try:
                    span.set_status("internal_error")
                except Exception:
                    pass
                return rendered

    # -- context the model actually sees ----------------------------------
    def _context(self, messages: list[dict]) -> list[dict]:
        if self.mode == "legacy":
            return messages  # everything, raw, every time
        # optimized: system + user verbatim; tool results already stored
        # summarised in history, so the history *is* the trimmed context.
        return messages

    # -- main loop ----------------------------------------------------------
    def ask(self, question: str) -> RunStats:
        stats = RunStats(mode=self.mode)
        conversation_id = f"carelens-{uuid.uuid4().hex[:10]}"
        set_conversation(conversation_id)
        messages: list[dict] = [
            message("system", [text_part(SYSTEM_PROMPT)]),
            message("user", [text_part(question)]),
        ]
        started = time.perf_counter()
        with sentry_sdk.start_span(
            name=f"invoke_agent {AGENT_NAME}",
            attributes={
                "sentry.op": "gen_ai.invoke_agent",
                "gen_ai.operation.name": "invoke_agent",
                "gen_ai.agent.name": AGENT_NAME,
                "gen_ai.conversation.id": conversation_id,
                "gen_ai.input.messages": dumps(messages),
                "gen_ai.system_instructions": SYSTEM_PROMPT,
                "carelens.mode": self.mode,
            },
        ) as root:
            max_steps = 14 if self.mode == "legacy" else 10
            for _ in range(max_steps):
                context = self._context(messages)
                with sentry_sdk.start_span(
                    name=f"chat {self.backend.name}",
                    attributes={
                        "sentry.op": "gen_ai.chat",
                        "gen_ai.operation.name": "chat",
                        "gen_ai.provider.name": self.backend.provider,
                        "gen_ai.request.model": self.backend.name,
                        "gen_ai.agent.name": AGENT_NAME,
                        "gen_ai.input.messages": dumps(context),
                        "gen_ai.tool.definitions": dumps(self.tool_defs),
                    },
                ) as chat_span:
                    result: ChatResult = self.backend.chat(context, self.tool_defs)
                    stats.chat_calls += 1
                    stats.input_tokens += result.input_tokens
                    stats.output_tokens += result.output_tokens
                    out_parts = []
                    if result.text:
                        out_parts.append(text_part(result.text))
                    out_parts += [
                        tool_call_part(c.id, c.name, c.arguments)
                        for c in result.tool_calls
                    ]
                    chat_span.set_attribute("gen_ai.response.model", result.response_model)
                    chat_span.set_attribute("gen_ai.response.id", result.response_id)
                    chat_span.set_attribute(
                        "gen_ai.response.finish_reasons", [result.finish_reason]
                    )
                    chat_span.set_attribute("gen_ai.usage.input_tokens", result.input_tokens)
                    chat_span.set_attribute("gen_ai.usage.output_tokens", result.output_tokens)
                    chat_span.set_attribute("gen_ai.output.messages", dumps(
                        [message("assistant", out_parts)]))

                if not result.tool_calls:
                    stats.answer = result.text or ""
                    messages.append(message("assistant", out_parts))
                    break

                messages.append(message("assistant", out_parts))

                def run_one(call: ToolCallRequest) -> tuple[ToolCallRequest, str]:
                    cache_key = f"{call.name}:{dumps(call.arguments)}"
                    if self.mode == "optimized" and cache_key in self.cache:
                        stats.cache_hits += 1
                        return call, self.cache[cache_key]
                    stats.tool_calls += 1
                    rendered = self._execute_tool(call, stats)
                    if self.mode == "optimized" and '"error"' not in rendered:
                        self.cache[cache_key] = rendered
                    return call, rendered

                if self.mode == "optimized" and len(result.tool_calls) > 1:
                    with ThreadPoolExecutor(max_workers=4) as pool:
                        outcomes = list(pool.map(run_one, result.tool_calls))
                else:
                    outcomes = [run_one(c) for c in result.tool_calls]

                for call, rendered in outcomes:
                    stored = (
                        summarize_result(call.name, _safe_loads(rendered))
                        if self.mode == "optimized"
                        else rendered
                    )
                    messages.append(
                        message("tool", [tool_result_part(call.id, stored)])
                    )
            root.set_attribute("gen_ai.output.messages", dumps(messages[-1:]))
            root.set_attribute("carelens.chat_calls", stats.chat_calls)
            root.set_attribute("carelens.tool_calls", stats.tool_calls)
            root.set_attribute("carelens.tool_errors", stats.tool_errors)
            root.set_attribute("carelens.cache_hits", stats.cache_hits)
            root.set_attribute("carelens.total_input_tokens", stats.input_tokens)
            root.set_attribute("carelens.total_output_tokens", stats.output_tokens)
        stats.wall_seconds = round(time.perf_counter() - started, 3)
        return stats


def _safe_loads(rendered: str):
    import json

    try:
        return json.loads(rendered)
    except Exception:
        return rendered
