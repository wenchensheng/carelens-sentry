# Fix Report — the lowercase-filter / fake-0% bug

**Date:** 2026-12-18 (America/New_York)
**Bug:** For "What is the denial rate for Cigna imaging claims?", the model
called `denial_rate` with `service_line="imaging"` (lowercase). The dataset
stores `"Imaging"`; the tool matched case-sensitively, matched zero rows,
and reported `denial_rate_pct: 0` — a fake 0% that the two agent modes then
narrated into two different wrong answers. Ground truth (data/claims.csv):
Cigna × Imaging = 16 claims, 3 denied, **18.75%**.

**To apply the fix on the Windows copy, replace exactly these 3 files**
(paths relative to the project root, i.e. inside `sentry-challenge\`):

## 1. `src\carelens\data_tools.py`

- Added a `_matches()` helper: categorical filter values are compared
  case-insensitively (`str.casefold()`, whitespace-trimmed) against the
  dataset's stored values.
- `denial_rate`: the `payer` and `service_line` filters now use
  `_matches()` instead of `!=`. A filter naming a real category in any
  case returns the real rows.
- `aggregate_costs`: its optional `payer` filter now uses `_matches()`
  too (same bug, same fix).
- `denial_rate` over zero matching rows no longer returns a fake rate:
  it returns `denial_rate_pct: None` plus `"no_matching_claims": True`
  (with `claims_considered: 0`, `denied: 0`). Non-empty results are
  unchanged, including the `filter` echo.

## 2. `src\carelens\agent.py`

- `SYSTEM_PROMPT` (shared by both backends) gained one rule: if a tool
  result reports zero matching claims (`claims_considered` is 0, a null
  rate, or a `no_matching_claims` marker), state plainly that no claims
  match those filters — never state a numeric rate for an empty result,
  and never claim that no claims were denied.

## 3. `src\carelens\llm.py`

- `LocalPlanner._answer` (the deterministic planner's answer formatter —
  its equivalent of following the system prompt) now honours the same
  rule: when the `denial_rate` result carries `no_matching_claims` or a
  null `denial_rate_pct`, it answers "No claims match the filters (…),
  so no denial rate can be computed." instead of formatting a
  percentage. Non-empty answers are byte-identical to before.

No other files changed. No data files changed.

## Verification (local, deterministic planner backend, no DSN)

Direct tool calls:

```
denial_rate(payer='Cigna', service_line='imaging')
  -> claims_considered=16, denied=3, denial_rate_pct=18.75      ✅ (was 0/0/0.0)
denial_rate(payer='Cigna', service_line='Imaging')  -> 16 / 3 / 18.75   ✅
denial_rate(payer='cigna', service_line='IMAGING')  -> 16 / 3 / 18.75   ✅
denial_rate(payer='Cigna') -> 109 / 26 / 23.85                          ✅ unchanged
denial_rate(payer='Nonexistent')
  -> claims_considered=0, denied=0, denial_rate_pct=None,
     no_matching_claims=True                                            ✅ (was 0.0)
aggregate_costs('service_line', payer='cigna') -> all 6 service lines,
  109 claims total                                                      ✅ case-insensitive
top_providers(1) -> Riverside General Hospital, billed 175242.29        ✅ unchanged
Planner _answer on the empty result:
  "No claims match the filters (payer=Nonexistent), so no denial rate
   can be computed."                                                    ✅ no numeric rate
```

`python scripts/run_benchmark_extended.py` end-to-end (exit 0):

- Q7 "denial rate for Cigna imaging claims" → **18.75% (3 of 16)** in
  both legacy and optimized modes.
- Q3 "denial rate for Cigna" → 23.85% (26 of 109), unchanged.
- All 7 answers IDENTICAL across modes; script prints
  "OK: all 7 answers identical across modes."
