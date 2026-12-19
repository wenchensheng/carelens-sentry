# CareLens — a claims analyst agent, traced with Sentry Agent Tracing

CareLens answers plain-English questions about a synthetic US healthcare
claims dataset (600 fictional claims — no PHI) using four tools:
`dataset_overview`, `aggregate_costs`, `top_providers`, and `denial_rate`.

The point of the project is not the answers. It's that the agent ships in
two modes — `legacy` (the way it was first written) and `optimized` (what
Sentry Agent Tracing argued for) — so you can watch the traces indict the
first version and acquit the second:

| 3-question benchmark | legacy | optimized |
| --- | ---: | ---: |
| Model calls | 12 | 6 |
| Tool calls | 9 | 3 |
| Tool errors | 1 | 0 |
| Input tokens | 7,607 | 2,589 (−66%) |
| Wall time | 0.96 s | 0.42 s |

📖 **Write-up:** [I Traced My Healthcare Claims Agent with Sentry — the Loop Got Cheaper, Then the Trace Caught a Confidently Wrong Answer](https://dev.to/wenchensheng/i-traced-my-healthcare-claims-agent-with-sentry-the-loop-got-cheaper-then-the-trace-caught-a-35np) — Sentry Agent Tracing Challenge submission (DEV, Dec 2026).

What was wrong with `legacy`, all visible in its trace waterfall:

1. **Context bloat.** Every model call resent the full history including
   raw tool JSON. Input tokens per call climbed 318 → 557 → 648 → 887 →
   1,126 within a single question.
2. **A broken tool call.** The planner asked `aggregate_costs` for
   `group_by="provider_name"`, which isn't a valid grouping — one wasted
   model call, one errored tool span, one recovery call.
3. **A redundant "double-check".** The planner re-ran
   `dataset_overview` before answering every question.
4. **Serial everything.** One tool call per model turn, no caching —
   asking the same three questions re-executed identical calls.

`optimized` fixes each one the trace pointed at: tool results are
summarised before entering the context, independent tool calls in a
turn run in parallel, identical calls are served from a cache, and the
invalid argument is never emitted.

## Tracing

Manual instrumentation with `sentry-sdk` 3.x, following Sentry's GenAI
span conventions. One question = one trace:

```
invoke_agent CareLens                 gen_ai.invoke_agent
|-- chat <model>                      gen_ai.chat
|-- execute_tool aggregate_costs      gen_ai.execute_tool
`-- ...
```

Model spans carry `gen_ai.request.model`, `gen_ai.usage.input_tokens`,
`gen_ai.usage.output_tokens`, input/output messages and tool
definitions; tool spans carry `gen_ai.tool.name`,
`gen_ai.tool.call.arguments` and `gen_ai.tool.call.result` (errors set
`error.type` and an error status). Each question is linked with
`gen_ai.conversation.id`, so runs show up under Sentry's AI Agents /
Conversations views.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# Inspect the exact span tree locally — no Sentry account needed:
python scripts/verify_spans.py

# Ask a question (spans are created but not sent without a DSN):
python run_agent.py "What is the denial rate for Cigna?"
python run_agent.py --mode legacy "Which provider billed the most in total?"

# Stream traces to your own Sentry project (free Developer plan works):
export SENTRY_DSN="https://…@…ingest.sentry.io/…"
python scripts/run_benchmark.py
```

## Model backends

- **Default — local planner.** A deterministic, rule-based stand-in
  model (`carelens-planner-1`) so the whole project reproduces offline
  at $0. Token counts are estimated from the exact payloads
  (chars / 4) and labelled as estimates; the inefficiencies it exhibits
  in `legacy` mode are real properties of the harness, not staged
  numbers.
- **Optional — real model.** Set `OLLAMA_MODEL=qwen2.5:7b` (and
  optionally `OLLAMA_HOST`) to run an open-weight model through a local
  Ollama instance; token counts then come from Ollama's real
  `prompt_eval_count` / `eval_count`.

## Layout

```
run_agent.py                  CLI: ask one question
scripts/generate_data.py      regenerate the synthetic dataset (seeded)
scripts/run_benchmark.py      legacy vs optimized, same 3 questions
scripts/verify_spans.py       capture + print the span tree offline
src/carelens/agent.py         the agent loop + the two modes
src/carelens/data_tools.py    the four tools over data/claims.csv
src/carelens/llm.py           local planner + Ollama backends
src/carelens/tracing.py       Sentry init + GenAI span helpers
data/claims.csv               600 synthetic claims
article-draft.md              the DEV challenge submission post
```

MIT licensed. Built for the
[Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)
on DEV.
