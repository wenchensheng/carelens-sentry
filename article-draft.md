---
title: "I Traced My Healthcare Claims Agent with Sentry — the Loop Got Cheaper, Then the Trace Caught a Confidently Wrong Answer"
published: false
tags: sentrychallenge, ai, healthcare, observability
---

<!-- Tag note (delete before publishing): dev.to allows 4 tags. The four above
     mix the challenge tag with searchable ones. Alternates worth considering:
     sentry, ollama, agents, devchallenge. -->

*This is a submission for the [Sentry Agent Tracing Challenge](https://dev.to/challenges/sentry-2026-12-02)*

## What I built

I work in healthcare BI, so I built the kind of agent I actually want on my team. **CareLens** answers plain-English questions about a healthcare claims dataset — 600 fictional claims, no PHI — using four tools:

- `dataset_overview` — schema, row count, providers, payers, service lines
- `aggregate_costs` — billed/paid sums grouped by provider, payer, service line, or status
- `top_providers` — providers ranked by billed or paid amount
- `denial_rate` — share of denied claims, optionally filtered by payer and/or service line

The harness is a few hundred lines of plain Python with manual Sentry instrumentation — no agent framework. The agent ships in **two modes**: `legacy`, the loop as I first wrote it, and `optimized`, the loop after I fixed what the traces pointed at (tool results summarised before they re-enter the context, independent tool calls batched into one turn, identical calls served from a cache, no redundant re-checks).

It also has **two interchangeable model backends**, and keeping them straight matters for everything below:

- a **deterministic local planner** — reproducible offline for $0; its token counts are estimated from the real payloads (chars / 4) and labelled as estimates
- a **real model** — `qwen2.5:7b` running locally through Ollama, with true token counts from the provider

Every result in this post is labelled with which backend produced it. That distinction turned out to be the whole story.

## How the tracing works

A hand-rolled loop gets no auto-instrumentation, so I used the Sentry Python SDK with manual GenAI spans. One question = one trace:

```
invoke_agent CareLens                 gen_ai.invoke_agent   (root)
|-- chat <model>                      gen_ai.chat
|-- execute_tool <tool>               gen_ai.execute_tool
`-- ...
```

Chat spans carry `gen_ai.request.model`, `gen_ai.usage.input_tokens` / `output_tokens`, the input/output messages, and tool definitions. Tool spans carry `gen_ai.tool.name`, `gen_ai.tool.call.arguments`, and `gen_ai.tool.call.result`; a failed call also sets `error.type` and an error status. Two details worth stealing:

- **Tool spans are siblings of chat spans, never children** — otherwise model latency takes the blame for time the tools spent.
- **The chat span closes before tools run**, for the same reason.

Each question runs under its own `gen_ai.conversation.id`, so runs group cleanly in Sentry's AI Agents and Conversations views.

## Act 1: The planner runs — the waste ceiling of a sloppy loop

With the deterministic planner, the legacy loop indicted itself. On one question — *"Which provider billed the most in total?"* — input tokens per model call climbed 318 → 557 → 648 → 887 → 1,126, because legacy resent the entire history, raw tool JSON included, on every call. The same trace showed a tool call with `group_by="provider_name"` — a grouping that doesn't exist — erroring out and being silently recovered from, and a redundant second `dataset_overview` "double-check" before the final answer. None of that was visible in the output. All of it was visible in the waterfall.

The 3-question benchmark (deterministic planner backend):

| Metric | legacy | optimized |
| --- | ---: | ---: |
| Model calls | 12 | 6 |
| Tool calls | 9 | 3 |
| Tool errors | 1 | 0 |
| Cache hits | 0 | 2 |
| Input tokens | 7,607 | 2,589 (**−66%**) |
| Output tokens | 379 | 300 |
| Wall time | 0.96 s | 0.42 s |

The 7-question extended run (same planner backend) held the same shape:

| Metric | legacy | optimized |
| --- | ---: | ---: |
| Model calls | 27 | 14 |
| Tool calls | 20 | 6 |
| Tool errors | 1 | 0 |
| Cache hits | 0 | 6 |
| Input tokens | 16,892 | 6,073 (**−64.0%**) |
| Output tokens | 835 | 682 |
| Wall time | 2.16 s | 0.98 s |

Answers identical in both modes, including the two that matter later: Riverside General Hospital billed the most ($175,242.29), and Cigna's denial rate is 23.85% (26 of 109 claims).

I want to be precise about what these numbers are: they are the **waste ceiling of a deliberately unoptimized loop**, measured with a deterministic stand-in model. They show what the harness fixes *can* save when the loop is the wasteful part. They are not a promise about real models — which is exactly what I checked next.

## Act 2: The real model humbles the headline

Same harness, same 3 questions, real model this time: `qwen2.5:7b` via Ollama.

Both modes answered everything identically and correctly — Riverside General Hospital, $175,242.29; Cigna denial rate, 23.85%. The efficiency story, though, shrank to a fraction of the planner headline:

| Metric | legacy | optimized |
| --- | ---: | ---: |
| Input tokens | 2,564 | 2,458 (**−4.1%**) |
| Output tokens | — | **−25%** vs legacy |
| Wall time | 88.05 s | 52.99 s |

One honesty note on that wall-clock gap: the legacy figure includes the model's cold load on the first question, so the −40% overstates the steady-state difference. The defensible summary is narrower: **when the model is already economical — no rambling, no redundant self-checks — harness savings narrow to latency and output length.** The 7B model simply doesn't have the planner's bad habits, so there was less waste to remove.

At this point I could have written the tidy version of this post: "traces found waste, I fixed it, real model confirms modest gains." Then I ran seven questions instead of three.

## Act 3: Seven questions, one wrong answer, two confident stories

The 7-question set adds payer comparisons, a service-line breakdown, a monthly-trend question, and a two-filter question: *"What is the denial rate for Cigna imaging claims?"*

First, the efficiency result inverted. Plainly: on this run the optimized loop cost **more**, not less.

| Metric (real model, 7 questions, pre-fix) | legacy | optimized |
| --- | ---: | ---: |
| Model calls | 14 | 16 |
| Tool calls | 7 | 9 |
| Input tokens | 6,147 | 7,405 (**+20.5%**) |
| Wall time | ~217 s | ~230 s |

Harder questions made the optimized loop take extra turns, and the savings from Acts 1–2 evaporated. That's a result, and it's in this post because it's true.

But the important finding was in the answers. On the Cigna imaging question, the two modes disagreed — and both were wrong:

- **legacy:** "There were no imaging claims submitted to Cigna in this dataset, so the denial rate cannot be calculated."
- **optimized:** "The denial rate for Cigna imaging claims is 0.0%. No claims were denied under this filter."

Ground truth, straight from the data: there are **16 Cigna imaging claims, 3 of them denied — a denial rate of 18.75%**.

So I went to the traces. This is the part where instrumenting with GenAI spans paid for itself, because the chat window showed me two contradictory answers and nothing else. The trace showed the tool layer was **identical in both modes**:

- The model sent `denial_rate` the arguments `{payer: "Cigna", service_line: "imaging"}` — lowercase `"imaging"`.
- The dataset stores `"Imaging"`, capital I. The tool matched case-sensitively.
- The tool returned `{claims_considered: 0, denied: 0, denial_rate_pct: 0}`.
- Each mode then narrated that ambiguous 0 into a different confident story.

The failure chain has four layers, and every layer had to hold for the wrong answer to ship:

1. **The model normalises the filter to lowercase** — a completely natural thing for an LLM to do.
2. **The tool matches case-sensitively** — so a real category silently matches zero rows.
3. **The tool encodes 0/0 as 0%** instead of null / "no data" — manufacturing a plausible-looking number out of an empty set.
4. **The model fills the ambiguity with a story** — "no such claims exist" in one mode, "none were denied" in the other. Same tool result, two fabrications.

The control evidence was sitting in the same traces: the unfiltered Cigna question — `denial_rate` with `{payer: "Cigna"}` only — worked perfectly in both modes, returning 109 claims and 23.85%. The tool wasn't broken in general. It was broken at exactly the seam between how models phrase filters and how data happens to be capitalised.

Without the trace, I would have had two fluent, contradictory answers and no way to know either was wrong. With it, the bug took minutes to localise.

## Act 4: The fix, verified in the traces

Three changes, one per layer of the chain that I could actually fix:

1. **Case-insensitive categorical filter matching.** Filter values are compared case-folded and trimmed against the stored values, in `denial_rate` and in `aggregate_costs`' payer filter. `"imaging"`, `"Imaging"`, and `"IMAGING"` now return the same rows.
2. **Empty results stop pretending to be numbers.** A rate computed over zero matching rows now returns `denial_rate_pct: null` plus an explicit `"no_matching_claims": true` marker, instead of `0`.
3. **A system-prompt honesty rule.** If a tool result reports zero matching claims — a null rate or the no-matching marker — the agent must say plainly that no claims match those filters. It must never state a numeric rate for an empty result, and never claim that no claims were denied.

Then I re-ran the **same 7 questions, same model, same laptop**. On the Cigna imaging question, both modes now answer **18.75%** — and the new trace shows why: for the same lowercase input `"imaging"`, the tool span's result is now `{claims_considered: 16, denied: 3, denial_rate_pct: 18.75}`. All four numeric questions in the set came back identical across modes after the fix.

One more honest note: the fix was about correctness, not cost. The optimized loop still used more input tokens than legacy on this question set after the fix. Fixing the loop's manners and fixing its truthfulness turned out to be separate jobs.

## Limitations

I'd rather state these than let a judge find them:

- **One small local model** (qwen2.5:7b) on **one laptop**. A frontier model might never lowercase that filter — or might fail somewhere subtler. The failure chain is the finding, not the specific model.
- **Fictional data.** 600 synthetic claims, seeded and regenerable. No PHI, no real payer contracts, no production stakes — the stakes in this post are methodological.
- **The small model wobbled on the open-ended question.** Asked for a monthly trend, the toolset has no month grouping, so there is no correct tool path. Legacy fell back to a dataset summary; the real model in optimized mode speculated about a hypothetical monthly breakdown instead of cleanly declining. A toolset gap became a model-behaviour gap — noted, not fixed here.
- **Efficiency results are workload-dependent.** The harness helps most when the loop is the wasteful part (Act 1), a little when the model is already tidy (Act 2), and not at all on a question set where the optimized loop takes extra turns (Act 3). Anyone quoting you a single "we cut tokens by X%" number for an agent harness is showing you one workload.

## What I'm taking to my day job

An agent that answers correctly can still be broken — in cost, in silent error recovery, and, it turns out, in facts. The output alone told me none of that. The trace told me all of it: where the tokens went, which tool call had been failing quietly for weeks, and why two runs of the same agent gave two different wrong answers to the same question. If your agent's answers matter — and in healthcare, denial rates are exactly the kind of number someone acts on — the trace isn't observability garnish. It's the only place the truth about the run actually lives.

## Code

The full project — harness, both backends, both benchmark scripts, the synthetic dataset, and the fix — is on GitHub: **https://github.com/wenchensheng/carelens-sentry**

Code + data are in the repo (MIT). The planner backend reproduces every Act 1 number offline for $0; set `OLLAMA_MODEL=qwen2.5:7b` and `SENTRY_DSN` to reproduce the rest against your own Sentry project.

<!-- ================================================================
     SCREENSHOT SHOT-LIST — delete this whole section before publishing.
     All traces are in your own Sentry project (org: chensheng-wen,
     project: carelens). Suggested placement in the post:

     (a) Baseline real-model trace (Act 2) — span waterfall:
         trace e692f35c544f464e8b9a7b3cabd7478d
         Place after the Act 2 metrics table.

     (b) BEFORE trace (Act 3) — the denial_rate span for the Cigna
         imaging question, expanded to show tool input
         service_line="imaging" and tool output
         {claims_considered: 0, denied: 0, denial_rate_pct: 0}:
         trace a571ef7b14a04a48aa6bdd749da4c248
         Place inside Act 3, right after the four-layer failure chain.

     (c) AFTER trace (Act 4) — the same denial_rate span after the fix,
         showing {claims_considered: 16, denied: 3,
         denial_rate_pct: 18.75} for the same lowercase input:
         trace 5fd944abe81647b2a881f08980581dd7
         Place inside Act 4, after the re-run paragraph.

     (d) The before/after metrics table — screenshot the Act 1 and
         Act 3 tables side by side, or the Sentry AI Agents overview
         showing legacy vs optimized runs across both backends.
         Place in Act 1 or as the post's closing visual.
     ================================================================ -->
