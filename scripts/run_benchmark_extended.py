#!/usr/bin/env python3
"""Extended benchmark: the original three questions plus four more,
run in legacy and optimized mode with a per-question answer-equality
check. The original 3-question benchmark (run_benchmark.py) and the
numbers in the DEV post are untouched — this is a separate, larger run.

    python scripts/run_benchmark_extended.py            # local, no DSN needed
    SENTRY_DSN=... python scripts/run_benchmark_extended.py

Added questions (and the tool path each one exercises):
  * payer comparison        -> aggregate_costs(group_by="payer")
  * service-line breakdown  -> aggregate_costs(group_by="service_line")
  * monthly trend           -> no month grouping exists in the toolset,
                               so both modes fall back to dataset_overview
                               (identical answers; legacy still pays for
                               its redundant double-check call)
  * multi-filter denial     -> denial_rate(payer="Cigna",
                               service_line="Imaging") — both supported
                               filters at once
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import sentry_sdk  # noqa: E402

from carelens.agent import Agent  # noqa: E402
from carelens.tracing import init_sentry  # noqa: E402

QUESTIONS = [
    # --- the original three (same as run_benchmark.py) ---
    "What does this dataset contain?",
    "Which provider billed the most in total?",
    "What is the denial rate for Cigna?",
    # --- the extension ---
    "How do the payers compare on total billed and paid amounts?",
    "Break down billed and paid amounts by service line.",
    "How do billed amounts trend month by month across the year?",
    "What is the denial rate for Cigna imaging claims?",
]


def run_mode(mode: str) -> tuple[dict, dict]:
    agent = Agent(mode=mode)
    agg = {"chat": 0, "tools": 0, "errors": 0, "cache": 0, "tin": 0, "tout": 0, "wall": 0.0}
    answers: dict[str, str] = {}
    for q in QUESTIONS:
        s = agent.ask(q)
        agg["chat"] += s.chat_calls
        agg["tools"] += s.tool_calls
        agg["errors"] += s.tool_errors
        agg["cache"] += s.cache_hits
        agg["tin"] += s.input_tokens
        agg["tout"] += s.output_tokens
        agg["wall"] += s.wall_seconds
        answers[q] = s.answer
        print(f"[{mode}] {q}\n  -> {s.answer.splitlines()[0]}")
    return agg, answers


def main() -> None:
    init_sentry()
    totals, all_answers = {}, {}
    for mode in ("legacy", "optimized"):
        totals[mode], all_answers[mode] = run_mode(mode)
    sentry_sdk.flush(timeout=10)

    leg, opt = totals["legacy"], totals["optimized"]
    print(f"\n=== Before / after ({len(QUESTIONS)} questions) ===")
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

    print("\n=== Answer equality (legacy vs optimized) ===")
    mismatches = 0
    for q in QUESTIONS:
        same = all_answers["legacy"][q] == all_answers["optimized"][q]
        mismatches += 0 if same else 1
        print(f"{'IDENTICAL' if same else 'MISMATCH '}  {q}")
    if mismatches:
        print(f"\nFAIL: {mismatches} question(s) answered differently by the two modes.")
        sys.exit(1)
    print(f"\nOK: all {len(QUESTIONS)} answers identical across modes.")


if __name__ == "__main__":
    main()
