"""Sentry Agent Tracing instrumentation for CareLens.

Manual instrumentation with the Sentry Python SDK (3.x), following the
GenAI span conventions Sentry's AI Agents views understand:

    invoke_agent CareLens            op: gen_ai.invoke_agent   (root span)
    |-- chat <model>                 op: gen_ai.chat           (one per LLM call)
    |-- execute_tool <tool name>     op: gen_ai.execute_tool   (one per tool call)
    `-- ...

Attributes follow the semantic conventions documented at
https://docs.sentry.io/product/insights/ai/agents/ — model calls carry
``gen_ai.request.model`` and ``gen_ai.usage.*_tokens``; tool calls carry
``gen_ai.tool.name``, ``gen_ai.tool.call.arguments`` and
``gen_ai.tool.call.result``. Messages are JSON strings in Sentry's
``{role, parts}`` format.

If SENTRY_DSN is not set the agent still runs end to end; the spans are
simply not sent anywhere. ``scripts/verify_spans.py`` captures the
transaction locally so you can inspect the exact span tree offline.
"""

from __future__ import annotations

import json
import os

import sentry_sdk

AGENT_NAME = "CareLens"


def init_sentry() -> bool:
    """Initialise the SDK if a DSN is configured. Returns True if active."""
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn:
        return False
    sentry_sdk.init(
        dsn=dsn,
        traces_sample_rate=1.0,
        release=os.environ.get("SENTRY_RELEASE", "carelens@1.0.0"),
        environment=os.environ.get("SENTRY_ENVIRONMENT", "local"),
    )
    return True


def set_conversation(conversation_id: str) -> None:
    """Link every span of one question to a single Sentry Conversation."""
    try:
        sentry_sdk.ai.set_conversation_id(conversation_id)  # SDK >= 3.1 helper
    except Exception:
        pass
    scope = sentry_sdk.get_current_scope()
    scope.set_tag("gen_ai.conversation.id", conversation_id)


def text_part(text: str) -> dict:
    return {"type": "text", "text": text}


def tool_call_part(call_id: str, name: str, arguments: dict) -> dict:
    return {
        "type": "tool_call",
        "id": call_id,
        "name": name,
        "arguments": arguments,
    }


def tool_result_part(call_id: str, result: str) -> dict:
    return {"type": "tool_call_response", "id": call_id, "result": result}


def message(role: str, parts: list[dict]) -> dict:
    return {"role": role, "parts": parts}


def dumps(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)
