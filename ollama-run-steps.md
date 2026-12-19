# Run CareLens against a real model (Ollama, Windows)

The default backend is the deterministic local planner. Setting
`OLLAMA_MODEL` switches the harness to a real open-weight model served
by a local Ollama instance — the Sentry spans then carry the model's
**real** token counts (`prompt_eval_count` / `eval_count`) instead of
payload estimates, with `gen_ai.provider.name = "ollama"`. The trace
structure does not change.

Verified 2026-12-18: the backend was exercised end-to-end against a
stub Ollama server (request shape, tool-call parsing, token mapping
into the `gen_ai.chat` spans, full agent loop). Three robustness fixes
were made to `OllamaBackend` — see the bottom of this file.

## What you need

| piece | size | notes |
| ----- | ---- | ----- |
| Ollama for Windows installer | ~1.2 GB | version-dependent; check ollama.com/download |
| `qwen2.5:7b` model | **4.7 GB** | Q4_K_M build; downloaded once by `ollama pull` |
| Free RAM while running | ~6 GB | model + context; close heavy apps if the laptop has 8 GB total |
| Sentry DSN | — | same one already used for the planner runs |

Total download ≈ **6 GB**. Budget **30–60 minutes** end to end on a
typical home connection, most of it unattended download time.

## Steps (PowerShell)

1. **Install Ollama** — either download and run the installer from
   https://ollama.com/download (Windows), or:

   ```powershell
   winget install Ollama.Ollama
   ```

   Ollama starts automatically and lives in the system tray; it serves
   `http://localhost:11434`. Sanity check in a browser or with
   `curl http://localhost:11434/api/tags` (an empty model list is fine
   at this point).

2. **Pull the model** (one time, ~5–20 min for 4.7 GB):

   ```powershell
   ollama pull qwen2.5:7b
   ```

3. **Go to the project folder** (the unzipped `sentry-challenge`):

   ```powershell
   cd $env:USERPROFILE\Downloads\sentry-challenge
   pip install -r requirements.txt   # already done for the planner runs; harmless to repeat
   ```

4. **Set the environment in this same PowerShell window** (env vars do
   not survive opening a new window — if you open a fresh one, set
   both again):

   ```powershell
   $env:OLLAMA_MODEL="qwen2.5:7b"
   $env:SENTRY_DSN="paste your DSN here"
   ```

   Optional: `$env:OLLAMA_HOST="http://localhost:11434"` — only needed
   if Ollama listens somewhere non-default.

5. **Run** (same commands as before; the backend switches itself):

   ```powershell
   python scripts\run_benchmark.py            # the 3-question baseline set
   python scripts\run_benchmark_extended.py   # or the 7-question set
   ```

6. **Look in Sentry** — the AI Agents view now shows provider
   `ollama`, model `qwen2.5:7b`, and real token counts on every
   `gen_ai.chat` span.

## Realistic timing on a Windows laptop (CPU only)

- First chat call loads the model into memory: ~10–30 s extra.
- Each model call after that: roughly **20 s – 2 min**, depending on
  CPU and how much context the legacy mode resends.
- A full 3-question benchmark in both modes: plan on **~5–15 minutes**.
  The 7-question extended set: **~10–30 minutes**. A discrete GPU, if
  the laptop has one, cuts this several-fold.
- If a call ever seems stuck for >5 minutes, check the Ollama tray
  icon / run `ollama ps` in another window to confirm the model is
  loaded; the harness allows up to 300 s per call before timing out.

## Honest caveats (real model ≠ planner)

- With a real model, **legacy vs optimized differ only in the agent
  loop** (context resending, summarisation, caching, parallel tool
  calls). The planner's scripted habits — the invalid
  `group_by="provider_name"` call, the redundant double-check — were
  planner behaviours; a real model makes its own choices, good and bad.
- Answers are **not guaranteed identical** between modes, and the
  extended script's equality check may legitimately fail with a real
  model. That is a finding about the model, not a harness bug.
- qwen2.5:7b follows the tool schemas well for this toolset, but if it
  ever calls a tool with wrong arguments you will see a real tool error
  in the trace — which is, of course, exactly what the challenge post
  is about.

## Backend fixes made during the 2026-12-18 check (`src/carelens/llm.py`, Ollama backend only)

1. **String-form tool arguments are now parsed.** Some Ollama
   versions/models return `function.arguments` as a JSON string rather
   than an object; before the fix that produced a tool error on every
   such call (verified against a stub server; now passes).
2. **Tool parameter hints are sent as schema descriptions.** The
   harness's parameter hints (e.g. `group_by: "provider|payer|
   service_line|status"`) were previously dropped, leaving the model
   to guess allowed values.
3. **Clearer failure when Ollama is unreachable.** A connection error
   now raises one readable message ("Could not reach Ollama at … Is
   Ollama running, and has the model been pulled? Try: ollama pull …")
   instead of a raw urllib traceback.
4. **Per-call timeout raised 120 s → 300 s** for cold model loads and
   slow CPU-only inference.
