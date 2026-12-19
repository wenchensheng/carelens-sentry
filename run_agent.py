#!/usr/bin/env python3
"""Ask CareLens one question.

    python run_agent.py "Which payer has the highest denial rate?"
    python run_agent.py --mode legacy "What are the top providers by billed amount?"

Set SENTRY_DSN to stream the trace to your Sentry project. Set
OLLAMA_MODEL (e.g. qwen2.5:7b) to use a real local model instead of
the built-in deterministic planner.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

import sentry_sdk  # noqa: E402

from carelens.agent import Agent  # noqa: E402
from carelens.tracing import init_sentry  # noqa: E402

DEFAULT_QUESTION = "What is the denial rate for Cigna?"


def main() -> None:
    parser = argparse.ArgumentParser(description="CareLens claims analyst agent")
    parser.add_argument("question", nargs="?", default=DEFAULT_QUESTION)
    parser.add_argument("--mode", choices=["legacy", "optimized"], default="optimized")
    args = parser.parse_args()

    active = init_sentry()
    agent = Agent(mode=args.mode)
    stats = agent.ask(args.question)
    sentry_sdk.flush(timeout=10)

    print(f"\nQ: {args.question}")
    print(f"A: {stats.answer}")
    print(
        f"\n[{stats.mode}] model calls: {stats.chat_calls} | tool calls: "
        f"{stats.tool_calls} (errors: {stats.tool_errors}, cache hits: "
        f"{stats.cache_hits}) | tokens in/out: {stats.input_tokens}/"
        f"{stats.output_tokens} | wall: {stats.wall_seconds}s"
    )
    print(
        "Trace: sent to Sentry."
        if active
        else "Trace: SENTRY_DSN not set — spans were created but not sent. "
        "Run scripts/verify_spans.py to inspect them locally."
    )


if __name__ == "__main__":
    main()
