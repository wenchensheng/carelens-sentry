# Extended benchmark results (7 questions)

Separate, larger run from `scripts/run_benchmark_extended.py` — the
original 3-question benchmark and the numbers in the DEV post are the
submitted baseline and are **not** changed by this run. Executed locally
in capture mode (no `SENTRY_DSN`), deterministic local planner backend,
2026-12-18.

## Before / after (7 questions)

| metric         | legacy | optimized |
| -------------- | -----: | --------: |
| model calls    |     27 |        14 |
| tool calls     |     20 |         6 |
| tool errors    |      1 |         0 |
| cache hits     |      0 |         6 |
| input tokens   | 16,892 |     6,073 |
| output tokens  |    835 |       682 |
| wall seconds   |   2.16 |      0.98 |

**Input-token reduction: 64.0%** — the same effect as the 3-question
baseline (66.0%), holding up at more than twice the question count.

## Answer equality

All 7 answers verified byte-identical between legacy and optimized mode
(the script exits non-zero on any mismatch):

| # | question | tool path | answer (first line / summary) |
| - | -------- | --------- | ----------------------------- |
| 1 | What does this dataset contain? | `dataset_overview` | 600 claims, 2026-01-01 → 2026-12-01, 8 providers, 5 payers |
| 2 | Which provider billed the most in total? | `aggregate_costs(provider)` | Breakdown; highest: Riverside General Hospital, $175,242.29 |
| 3 | What is the denial rate for Cigna? | `denial_rate(payer=Cigna)` | 23.85% (26 of 109) |
| 4 | How do the payers compare on total billed and paid amounts? | `aggregate_costs(payer)` | Breakdown by payer |
| 5 | Break down billed and paid amounts by service line. | `aggregate_costs(service_line)` | Breakdown by service line |
| 6 | How do billed amounts trend month by month across the year? | fallback: `dataset_overview` | Dataset summary (see note) |
| 7 | What is the denial rate for Cigna imaging claims? | `denial_rate(payer=Cigna, service_line=Imaging)` | 18.75% (3 of 16) |

## Honest notes

- **Monthly trend (Q6):** the toolset has no month grouping
  (`aggregate_costs` groups by provider / payer / service_line / status
  only), so both modes fall back to `dataset_overview` and answer with
  the dataset summary. The answers are identical, and the run still
  shows the legacy tax (a redundant second overview call), but CareLens
  cannot actually break results down by month today — a `month`
  grouping would be the fix if this question set grows.
- **Multi-filter (Q7)** exercises both supported `denial_rate` filters
  (payer + service_line) in a single call; the answer's scope label
  names the payer.
- The single legacy tool error is the known, intentional one from Q2
  (`group_by="provider_name"`), recovered in both the baseline and this
  run.
