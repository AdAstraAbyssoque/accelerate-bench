# Accelerate Bench Leaderboard

This directory tracks the official Benchmark v1.1 leaderboard definition, frozen public results, and submission instructions.

- **Website leaderboard (with per-task charts):** [acceleratebench.com/#leaderboard](https://acceleratebench.com/#leaderboard)
- **Harbor Hub live leaderboard:** [`accelerate-bench/accelerate-bench/main`](https://hub.harborframework.com/orgs/accelerate-bench/datasets/accelerate-bench?tab=leaderboard&leaderboard=main) (ID `d6a848b8-8b2e-4a63-b830-01e1a9cf1f6b`)
- **Submission guide:** [SUBMIT.md](SUBMIT.md)

## Official v1.1 Results

22 coding agents evaluated across all 32 tasks (including ICON) under pinned physical-core EPYC 9K84 verification — covering the 16 paper Table 1 agents and `GPT-6.3 Astra` (1 run per task), plus 5 post-paper additions marked <sup>‡</sup> reporting the 3-run mean (96 trials each). Score@1 and A<sub>τ</sub> are percentages; per-task rewards are recorded in [v1.1-results.json](v1.1-results.json).

<p align="center">
  <a href="https://raw.githubusercontent.com/AdAstraAbyssoque/accelerate-bench/main/assets/ab-leaderboard.svg">
    <picture>
      <source media="(max-width: 700px)" srcset="../assets/ab-leaderboard-mobile.svg">
      <img src="../assets/ab-leaderboard.svg" width="100%" alt="Score@1 across 32 tasks for 22 agents. GPT-6.3 Astra leads at 72.0%, followed by Claude Sonnet 5.5 at 67.4% and Gemini-4-Neon at 64.3%.">
    </picture>
  </a>
</p>

[Open the chart](https://raw.githubusercontent.com/AdAstraAbyssoque/accelerate-bench/main/assets/ab-leaderboard.svg) and hover over a bar to see the harness and speedup metrics.

| # | Model | Harness | Effort | Score@1 | GM | A<sub>1.25</sub> | A<sub>2</sub> |
|---:|---|---|---|---:|---:|---:|---:|
| 1 | GPT-6.3 Astra | Codex | max | **72.0** | 6.35× | 90.6 | 81.2 |
| 2 | Claude Sonnet 5.5 | Claude Code | high | **67.4** | 3.83× | 100.0 | 71.9 |
| 3 | Gemini-4-Neon<sup>‡</sup> | Claude Code | high | **64.3** | 5.43× | 82.3 | 67.7 |
| 4 | DeepSeek-V4.1-Flash-1214<sup>‡</sup> | Claude Code | max | **61.2** | 4.17× | 80.2 | 70.8 |
| 5 | Claude Opus 5.5<sup>†</sup> | Claude Code | high | **59.4** | 3.94× | 84.4 | 68.8 |
| 6 | MiniMax-M4<sup>‡</sup> | Claude Code | high | **49.8** | 3.17× | 74.0 | 53.1 |
| 7 | GPT-6.1 Sol | Codex | high | **49.2** | 2.42× | 78.1 | 50.0 |
| 8 | GLM-5.4<sup>‡</sup> | Claude Code | high | **47.7** | 2.90× | 76.0 | 46.9 |
| 9 | GPT-6 Astra | Codex | high | **47.2** | 2.40× | 75.0 | 53.1 |
| 10 | Hy4-Preview | Claude Code | high | **45.2** | 2.31× | 71.9 | 50.0 |
| 11 | Hy4 | Claude Code | high | **45.0** | 2.41× | 75.0 | 46.9 |
| 12 | Hy4-Flash<sup>‡</sup> | Claude Code | high | **42.8** | 2.39× | 70.8 | 41.7 |
| 13 | Kimi K3 | Claude Code | high | **42.5** | 2.47× | 68.8 | 40.6 |
| 14 | DeepSeek-V4.1-Flash-1017 | Claude Code | high | **40.1** | 2.28× | 65.6 | 34.4 |
| 15 | GLM-5.3 | Claude Code | high | **39.7** | 2.20× | 65.6 | 40.6 |
| 16 | GLM-5.3-Flash | Claude Code | high | **39.3** | 2.20× | 68.8 | 34.4 |
| 17 | DeepSeek-V4-Pro | Claude Code | high | **37.9** | 2.19× | 62.5 | 34.4 |
| 18 | GPT-6.1 Terra | Codex | high | **37.9** | 1.92× | 75.0 | 25.0 |
| 19 | DeepSeek-V4-Flash | Claude Code | high | **34.1** | 1.92× | 56.2 | 34.4 |
| 20 | GLM-5.2 | Claude Code | high | **34.0** | 1.98× | 46.9 | 37.5 |
| 21 | Grok 4.6 | Claude Code | high | **33.9** | 2.13× | 50.0 | 34.4 |
| 22 | Hy3 | Claude Code | high | **25.5** | 1.76× | 37.5 | 28.1 |

<sup>†</sup> The provider's safety system stopped the Claude Opus 5.5 runs on Graph sparsification, PRESTO, and VPIC; they count as failures with zero reward. On its remaining 29 tasks, Claude Opus 5.5 scores 65.6%.
<sup>‡</sup> Post-paper v1.1 additions (`Gemini-4-Neon`, `DeepSeek-V4.1-Flash-1214`, `MiniMax-M4`, `GLM-5.4`, `Hy4-Flash`) evaluated across 3 independent runs per task (3-run mean) under pinned single-CCX AMD EPYC 9K84 verification.

> [!NOTE]
> **Evaluation & Community Note:** Ongoing post-paper evaluations and leaderboard updates are maintained by Bowen Liu in a personal capacity. Because long-horizon 8-hour runs can occasionally be affected by upstream API availability, harness configuration differences, or evaluation-infrastructure variance, model teams and researchers who notice discrepancies or would like to align setups, verify results, or co-build Accelerate Bench are warmly welcome to reach out at [bliu690@connect.hkust-gz.edu.cn](mailto:bliu690@connect.hkust-gz.edu.cn).

## Metrics

For each task, the private verifier checks correctness ($C \in \{0, 1\}$) and times the candidate and unmodified reference alternately on the same workload:

```text
r = C × max(0, 1 − T_candidate / T_baseline)
```

- **Score@1 (%)**: mean reward $r \times 100$ across all 32 tasks (one scored run per task; 3-run mean for post-paper <sup>‡</sup> additions).
- **GM**: geometric mean speedup across all 32 tasks, counting incorrect or unaccelerated outcomes as $1.0\times$.
- **A<sub>1.25</sub> / A<sub>2</sub> (%)**: share of tasks that are correct and at least $1.25\times$ or $2.0\times$ faster than baseline.

## Files & Harbor Hub CLI

| File | Purpose |
|---|---|
| [`leaderboard.yaml`](leaderboard.yaml) | Harbor Hub curated leaderboard definition (`accelerate-bench/accelerate-bench/main`) |
| [`v1.1-results.json`](v1.1-results.json) | Benchmark v1.1 summary and per-task rewards for all 22 agents × 32 tasks |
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
