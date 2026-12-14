# Submitting to the Accelerate Bench Leaderboard

This guide describes how to evaluate a coding agent on **Accelerate Bench v1.1** (`v1.1-rc2`) and submit verified results for inclusion on the [website leaderboard](https://acceleratebench.com/#leaderboard) and the [Harbor Hub leaderboard](https://hub.harborframework.com/orgs/accelerate-bench/datasets/accelerate-bench?tab=leaderboard&leaderboard=main).

> [!NOTE]
> Official v1.1 rankings are curated to guarantee hardware parity, unmodified task digests, and clean timing isolation. Ongoing post-paper evaluations and leaderboard updates are maintained by Bowen Liu in a personal capacity. Because long-horizon 8-hour evaluations can occasionally encounter upstream API, harness-configuration, or infrastructure variance, model teams and researchers are warmly welcome to open an issue/PR or email [bliu690@connect.hkust-gz.edu.cn](mailto:bliu690@connect.hkust-gz.edu.cn) to align setups, review official scores, or co-build Accelerate Bench.

## 1. Evaluation Rules

To be comparable with paper Table 1 (`v1.1`), every submission must satisfy:

- **Unmodified canonical tasks:** Run exact `v1.1` / `v1.1-rc2` task packages verified against [`release/manifest.json`](../release/manifest.json) (no edits to task prompts, source code, workloads, correctness gates, or private verifiers).
- **Task coverage:**
  - **Full 32-task suite (required for official Table 1 comparison):** Run all 32 tasks via Harbor Hub (`accelerate-bench/accelerate-bench@v1.1-rc2`) or the [Hugging Face release](https://huggingface.co/datasets/AdAstraAbyssoque/accelerate-bench) verified with [`scripts/verify_source.py`](../scripts/verify_source.py).
  - **Historical 31-task snapshots:** Runs against historical Harbor Hub `v1.1` / `v1.1-rc1` tags omitted ICON and must be labeled explicitly; never mix 31-task and 32-task averages.
- **Single scored attempt (`Score@1`):** Run each task once within the default 8-hour agent budget and original per-task verifier timeout. Do not re-run valid low-scoring attempts to cherry-pick a higher score.
- **Infrastructure vs. agent failures:** Keep infrastructure and API outages separate from scored outcomes (and document any pre-declared replacement rule). Agent-caused build errors, timeouts, crashes, or incorrect outputs count as `reward = 0`.
- **Hardware & CPU isolation:** Pin agent, public-test, and private-verifier containers to dedicated physical cores (never shared SMT siblings) and score all tasks on a uniform machine profile. Report results from different hardware cohorts separately. See [docs/reproducibility.md](../docs/reproducibility.md) and [docs/native-runner.md](../docs/native-runner.md).

## 2. Running the Benchmark

### Option A: Harbor Hub (all 32 tasks, with optional Hub upload)

```sh
pip install harbor==0.22.0
export ANTHROPIC_API_KEY=...
harbor run -d accelerate-bench/accelerate-bench@v1.1-rc2 \
  -a claude-code -m anthropic/MODEL_ID \
  --ak reasoning_effort=high -n 1 --upload
```

### Option B: Full 32-task pinned-CPU native run (paper protocol)

Download and verify all 32 tasks from Hugging Face via `scripts/download_data.py`, then prepare and execute each task with explicit physical CPU sets via [`scripts/native_run.py`](../scripts/native_run.py) as described in [docs/native-runner.md](../docs/native-runner.md).

## 3. Reproducibility Checklist

Include the following records with every submission:

- [ ] **Exact model & harness identifiers:** Provider, wire model ID (not display name alone), reasoning effort, agent harness name and exact version.
- [ ] **Benchmark digest & integrity proof:** Release version (`v1.1` or `v1.1-rc2`), verified file manifest check output, and built container image IDs.
- [ ] **Host & isolation profile:** CPU model, core count, memory, OS/kernel, Docker version, and exact `cpuset` assignments for main, public-test, and verifier containers.
- [ ] **Complete per-task artifacts:** Input configs, agent traces/trajectories, final candidate digests matching the verified bytes, raw private-verifier logs, and alternating candidate/baseline wall-clock timings.
- [ ] **Recomputed aggregates:** `Score@1`, `GM`, `A1.25`, and `A2` recomputed directly from raw verifier measurements, plus an explicit log of any infrastructure retries or provider-stopped runs.
- [ ] **Sanitization check:** Confirm no API keys, provider tokens, or private host details appear in submitted logs or configs.

## 4. Harbor Hub Leaderboard Schema

Rows published to `accelerate-bench/accelerate-bench/main` must conform to the `metadata_schema` and `metrics_schema` in [`leaderboard.yaml`](leaderboard.yaml):

- **`metadata` (all required):**
  - `model_display` (string), `reasoning_effort` (string)
  - `agent_display`, `model_org`, `agent_org` (`{url, label}` link objects or URIs)
  - `date` (`YYYY-MM-DD`) and `display_date` (e.g. `Nov 16, 2026`)
- **`metrics` (all required):**
  - `score_at_1` (`0..100`) & `display_score_at_1` (e.g. `**67.4%**`)
  - `gm_speedup` (`>= 0`) & `display_gm_speedup` (e.g. `3.83×`)
  - `a_125` (`0..100`) & `display_a_125` (e.g. `100.0%`)
  - `a_2` (`0..100`) & `display_a_2` (e.g. `71.9%`)

## 5. Maintainer Hub Management

The curated leaderboard already exists on Harbor Hub as `accelerate-bench/accelerate-bench/main` (`d6a848b8-8b2e-4a63-b830-01e1a9cf1f6b`). Maintainers with an org-owner `HARBOR_API_KEY` can inspect or reconcile it via the Harbor CLI:

```sh
# Inspect live leaderboard rows
harbor hub leaderboard show accelerate-bench/accelerate-bench/main

# Dry-run / apply schema changes from leaderboard/leaderboard.yaml
harbor hub leaderboard update accelerate-bench/accelerate-bench/main \
  --config leaderboard/leaderboard.yaml --dry-run
harbor hub leaderboard update accelerate-bench/accelerate-bench/main \
  --config leaderboard/leaderboard.yaml
```
