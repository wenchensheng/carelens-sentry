#!/usr/bin/env python3
"""Verify the Sentry span tree locally — no Sentry account needed.

Installs a capture transport, runs one question in each mode, and
prints every streamed span (Sentry SDK 3.x "v2" span envelopes) with
its op and key GenAI attributes. This is exactly what arrives in
Sentry once SENTRY_DSN is set.

    python scripts/verify_spans.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import sentry_sdk  # noqa: E402
from sentry_sdk.transport import Transport  # noqa: E402

SPANS: list[dict] = []


class CaptureTransport(Transport):
    def capture_envelope(self, envelope):
        for item in envelope.items:
            if item.headers.get("type") == "span":
                payload = item.payload.json or {}
                SPANS.extend(payload.get("items", []))
        return None

    def capture_event(self, event):
        return None


def flat(span: dict) -> dict:
    return {k: v.get("value") for k, v in span.get("attributes", {}).items()}


def show(mode: str, spans: list[dict]) -> None:
    by_parent: dict[str, list[dict]] = {}
    root = None
    for s in spans:
        if s.get("is_segment") or not s.get("parent_span_id"):
            root = s
        by_parent.setdefault(s.get("parent_span_id", ""), []).append(s)

    def render(span: dict, depth: int) -> None:
        a = flat(span)
        keys = {
            k: a[k]
            for k in (
                "gen_ai.request.model",
                "gen_ai.tool.name",
                "gen_ai.usage.input_tokens",
                "gen_ai.usage.output_tokens",
                "gen_ai.tool.call.arguments",
                "error.type",
            )
            if k in a
        }
        dur = (span["end_timestamp"] - span["start_timestamp"]) * 1000
        print(f"{'  ' * depth}- {a.get('sentry.op'):<22} {span.get('name')} "
              f"({dur:.0f} ms) {keys}")
        for child in sorted(
            by_parent.get(span["span_id"], []), key=lambda c: c["start_timestamp"]
        ):
            render(child, depth + 1)

    print(f"\n### {mode}: trace {spans[0]['trace_id'][:8]} — {len(spans)} spans")
    if root:
        render(root, 0)


def main() -> None:
    sentry_sdk.init(
        dsn="https://public@example.ingest.sentry.io/1",
        traces_sample_rate=1.0,
        transport=CaptureTransport(),
    )
    from carelens.agent import Agent

    for mode in ("legacy", "optimized"):
        SPANS.clear()
        agent = Agent(mode=mode)
        stats = agent.ask("Which provider billed the most in total?")
        sentry_sdk.flush(timeout=5)
        show(mode, list(SPANS))
        print(
            f"    totals: {stats.chat_calls} model calls, {stats.tool_calls} "
            f"tool calls, {stats.tool_errors} errors, tokens "
            f"{stats.input_tokens} in / {stats.output_tokens} out"
        )


if __name__ == "__main__":
    main()
