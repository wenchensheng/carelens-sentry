#!/usr/bin/env python3
"""Run the same three questions in legacy and optimized mode and print
the before/after comparison the DEV post is built around.

    python scripts/run_benchmark.py            # local capture, no DSN needed
    SENTRY_DSN=... python scripts/run_benchmark.py   # also streams to Sentry
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import sentry_sdk  # noqa: E402

from carelens.agent import Agent  # noqa: E402
from carelens.tracing import init_sentry  # noqa: E402

QUESTIONS = [
    "What does this dataset contain?",
    "Which provider billed the most in total?",
    "What is the denial rate for Cigna?",
]


def main() -> None:
    init_sentry()
    totals = {}
    for mode in ("legacy", "optimized"):
        agent = Agent(mode=mode)
        agg = {"chat": 0, "tools": 0, "errors": 0, "cache": 0, "tin": 0, "tout": 0, "wall": 0.0}
        for q in QUESTIONS:
            s = agent.ask(q)
            agg["chat"] += s.chat_calls
            agg["tools"] += s.tool_calls
            agg["errors"] += s.tool_errors
            agg["cache"] += s.cache_hits
            agg["tin"] += s.input_tokens
            agg["tout"] += s.output_tokens
            agg["wall"] += s.wall_seconds
            print(f"[{mode}] {q}\n  -> {s.answer.splitlines()[0]}")
        totals[mode] = agg
    sentry_sdk.flush(timeout=10)

    leg, opt = totals["legacy"], totals["optimized"]
    print("\n=== Before / after (3 questions) ===")
    print(f"{'metric':<22}{'legacy':>10}{'optimized':>12}")
    for label, key in [
        ("model calls", "chat"), ("tool calls", "tools"),
        ("tool errors", "errors"), ("cache hits", "cache"),
        ("input tokens", "tin"), ("output tokens", "tout"),
    ]:
        print(f"{label:<22}{leg[key]:>10}{opt[key]:>12}")
    print(f"{'wall seconds':<22}{leg['wall']:>10.2f}{opt['wall']:>12.2f}")
    saved = 100.0 * (leg["tin"] - opt["tin"]) / max(leg["tin"], 1)
    print(f"\nInput-token reduction: {saved:.1f}%")


if __name__ == "__main__":
    main()
