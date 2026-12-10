# Accelerate Bench Leaderboard

This directory tracks the official Benchmark v1.1 leaderboard definition, frozen public results, and submission instructions.

- **Website leaderboard (with per-task charts):** [acceleratebench.com/#leaderboard](https://acceleratebench.com/#leaderboard)
- **Harbor Hub live leaderboard:** [`accelerate-bench/accelerate-bench/main`](https://hub.harborframework.com/orgs/accelerate-bench/datasets/accelerate-bench?tab=leaderboard&leaderboard=main) (ID `d6a848b8-8b2e-4a63-b830-01e1a9cf1f6b`)
- **Submission guide:** [SUBMIT.md](SUBMIT.md)

## Official v1.1 Results (Paper Table 1)

One run per agent and task across all 32 tasks (including ICON), with every final program scored on the same machine under pinned physical cores. Score@1 and A<sub>τ</sub> are percentages; per-task rewards are recorded in [v1.1-results.json](v1.1-results.json).

| # | Model | Harness | Effort | Score@1 | GM | A<sub>1.25</sub> | A<sub>2</sub> |
|---:|---|---|---|---:|---:|---:|---:|
| 1 | Claude Sonnet 5.5 | Claude Code | high | **67.4** | 3.83× | 100.0 | 71.9 |
| 2 | Claude Opus 5.5<sup>†</sup> | Claude Code | high | **59.4** | 3.94× | 84.4 | 68.8 |
| 3 | GPT-6.1 Sol | Codex | high | **49.2** | 2.42× | 78.1 | 50.0 |
| 4 | GPT-6 Astra | Codex | high | **47.2** | 2.40× | 75.0 | 53.1 |
| 5 | Hy4-Preview | Claude Code | high | **45.2** | 2.31× | 71.9 | 50.0 |
| 6 | Hy4 | Claude Code | high | **45.0** | 2.41× | 75.0 | 46.9 |
| 7 | Kimi K3 | Claude Code | high | **42.5** | 2.47× | 68.8 | 40.6 |
| 8 | DeepSeek-V4.1-Flash-1017 | Claude Code | high | **40.1** | 2.28× | 65.6 | 34.4 |
| 9 | GLM-5.3 | Claude Code | high | **39.7** | 2.20× | 65.6 | 40.6 |
| 10 | GLM-5.3-Flash | Claude Code | high | **39.3** | 2.20× | 68.8 | 34.4 |
| 11 | DeepSeek-V4-Pro | Claude Code | high | **37.9** | 2.19× | 62.5 | 34.4 |
| 12 | GPT-6.1 Terra | Codex | high | **37.9** | 1.92× | 75.0 | 25.0 |
| 13 | DeepSeek-V4-Flash | Claude Code | high | **34.1** | 1.92× | 56.2 | 34.4 |
| 14 | GLM-5.2 | Claude Code | high | **34.0** | 1.98× | 46.9 | 37.5 |
| 15 | Grok 4.6 | Claude Code | high | **33.9** | 2.13× | 50.0 | 34.4 |
| 16 | Hy3 | Claude Code | high | **25.5** | 1.76× | 37.5 | 28.1 |

<sup>†</sup> The provider's safety system stopped the Claude Opus 5.5 runs on Graph sparsification, PRESTO, and VPIC; they count as failures with zero reward. On its remaining 29 tasks, Claude Opus 5.5 scores 65.6%.

## Metrics

For each task, the private verifier checks correctness ($C \in \{0, 1\}$) and times the candidate and unmodified reference alternately on the same workload:

```text
r = C × max(0, 1 − T_candidate / T_baseline)
```

- **Score@1 (%)**: mean reward $r \times 100$ across all 32 tasks (one run per task).
- **GM**: geometric mean speedup across all 32 tasks, counting incorrect or unaccelerated outcomes as $1.0\times$.
- **A<sub>1.25</sub> / A<sub>2</sub> (%)**: share of tasks that are correct and at least $1.25\times$ or $2.0\times$ faster than baseline.

## Files & Harbor Hub CLI

| File | Purpose |
|---|---|
| [`leaderboard.yaml`](leaderboard.yaml) | Harbor Hub curated leaderboard definition (`accelerate-bench/accelerate-bench/main`) |
| [`v1.1-results.json`](v1.1-results.json) | Frozen v1.1 summary and per-task rewards for all 16 models × 32 tasks |
| [`SUBMIT.md`](SUBMIT.md) | Evaluation protocol, Harbor Hub schema contract, and submission checklist |

Inspect the live board from the command line with Harbor:

```sh
harbor hub leaderboard show accelerate-bench/accelerate-bench/main
```

Maintainers with org-owner credentials can reconcile the Hub schema from [`leaderboard.yaml`](leaderboard.yaml):

```sh
harbor hub leaderboard update accelerate-bench/accelerate-bench/main \
  --config leaderboard/leaderboard.yaml
```
