<div align="center">

<p align="center">
  <img src="assets/accelerate-bench-banner.png" alt="Accelerate Bench" width="900">
</p>

[![Website](https://img.shields.io/badge/Website-acceleratebench.com-2D68FF)](https://acceleratebench.com)
[![Leaderboard](https://img.shields.io/badge/Leaderboard-v1.1-009657)](https://acceleratebench.com/#leaderboard)
[![arXiv](https://img.shields.io/badge/arXiv-2611.20882-b31b1b)](https://arxiv.org/abs/2611.20882)
[![Harbor Hub](https://img.shields.io/badge/Harbor%20Hub-accelerate--bench-0F0F0F?logo=data%3Aimage%2Fpng%3Bbase64%2CiVBORw0KGgoAAAANSUhEUgAAAEAAAABACAMAAACdt4HsAAAAP1BMVEViYmLZ2dmTk5M3NzcAAAAAAAAAAAAXFxcAAAAAAADm5ua5ubkAAAAAAAAAAAAnJycAAAAAAAAAAAAAAAAAAABwY2aBAAAAEHRSTlP%2F%2F%2F%2F%2FXP4A%2F4vP%2F%2F8varL%2F%2BqIUWgAAAa9JREFUeNqtl4uyqyAMRXfEXF4i%2F%2F%2B3J6C3vq2SZmpnVFgkG4QE%2Fy5s6N3ouZofXT9ctcN5bzf3Xcy74TEgHXrPjPQI4PjG3FdA4i%2BWbgGD56%2Fmh2tA4keWrgCOH5o7B4z82MYzwIv%2BawKa%2Bq8IeBv%2FXge80v9kLibAwA02rAC%2BBeAXQOImSx8AN9p%2FgGsFuBnArHABzQrMKqBxCj4TgbY1sKwFtEs4yQhNBCUGqCKQGNDrAD2cDuCw2Ug6e2gB3G8sWGtoKR9adHSv4oZvQ64DWkBcMYYNGNHCTM%2Fkz%2BS9SztA7CiKIzEGa2Po5IcQIwknEBEbeUCEa4C8K2HI8LGTK5aByTKISy%2BSZwFs7zyQl8FI3LE0rkOhUALKG%2BFw2Ku010CaWIRs4xZgPgDzANB1k7uxAkoIod7XEA4e%2BAMg56JlJyKSIEBVRFNFRCSKeTuNm4WUp8uiCGlyNpatLXfLNBqzW0jqpaz%2BmNSfs3pD0W9p6k1Vva3rDxb10aY%2FXNXHuz7BUKc4%2BiRLnebpE019qqtPtvXpvr7g0Jc8%2BqJLX%2Fb9oPD8Qen7g%2BL7Vfn%2FBx9GVrPGBCJaAAAAAElFTkSuQmCC)](https://hub.harborframework.com/datasets/accelerate-bench/accelerate-bench)
[![Hugging Face](https://img.shields.io/badge/Hugging%20Face-full%20release-FFD21E?logo=huggingface&logoColor=000)](https://huggingface.co/datasets/AdAstraAbyssoque/accelerate-bench)
[![License](https://img.shields.io/badge/Code-Apache--2.0-606060)](LICENSE)

**A long-horizon coding agent benchmark for speeding up scientific computing applications**

[Tasks](#tasks) · [Running](#running-the-benchmark) · [Leaderboard](#leaderboard) · [Docs](#documentation--contamination) · [Citation](#citation)

</div>

Accelerate Bench evaluates whether coding agents can speed up real scientific computing applications while preserving numerical and physical correctness. Version 1.1 comprises **32 Harbor CPU tasks** across **8 scientific domains** (adapted from codes such as GROMACS, LAMMPS, Quantum ESPRESSO, OpenFOAM, ICON, and six supercomputing competitions). Each task gives the agent a working application, a fixed workload, an 8-hour budget, and public tests; a separate hidden verifier checks correctness and times end-to-end speedup on private inputs.

## Tasks

[Task files](tasks/) · [Resource limits](tasks/README.md#task-index-32-tasks) · [Per-task results](https://acceleratebench.com/#tasks) · [Harbor Hub `@v1.1-rc2`](https://hub.harborframework.com/datasets/accelerate-bench/accelerate-bench) · [Full archive on Hugging Face](https://huggingface.co/datasets/AdAstraAbyssoque/accelerate-bench)

<p align="center">
  <a href="https://raw.githubusercontent.com/AdAstraAbyssoque/accelerate-bench/main/assets/ab-domains.svg">
    <picture>
      <source media="(max-width: 700px)" srcset="assets/ab-domains-mobile.svg">
      <img src="assets/ab-domains.svg" width="100%" alt="Accelerate Bench v1.1 groups 32 tasks into 8 domains. The largest are fluids and atmosphere (7), numerics and graphs (6), and molecules and materials (5).">
    </picture>
  </a>
</p>

[Open the chart](https://raw.githubusercontent.com/AdAstraAbyssoque/accelerate-bench/main/assets/ab-domains.svg) to see resource limits on hover. Click a block to open the task on GitHub.

<details open>
<summary><strong>All 32 tasks on GitHub and Harbor Hub</strong></summary>

| Domain | Tasks (`tasks/` · Harbor Hub) |
|---|---|
| **Fluids & atmosphere** (7) | [Fluidity](tasks/fluidity-heat-checkpoint/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/fluidity-heat-checkpoint)) · [ICON](tasks/icon-atmosphere-checkpoint/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/icon-atmosphere-checkpoint)) · [MPAS-A](tasks/mpas-atmosphere-restart/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/mpas-atmosphere-restart)) · [NEMO](tasks/nemo-lock-exchange/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/nemo-lock-exchange)) · [OpenFOAM](tasks/openfoam-cavity-piso/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/openfoam-cavity-piso)) · [Palabos](tasks/palabos-lattice-boltzmann/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/palabos-lattice-boltzmann)) · [SU2](tasks/su2-transonic-euler/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/su2-transonic-euler)) |
| **Numerics & graphs** (6) | [HPCG-derived](tasks/hpcg-multigrid-pcg/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/hpcg-multigrid-pcg)) · [HPL-derived](tasks/hpl-dense-lu/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/hpl-dense-lu)) · [Graph sparsification](tasks/fegrass-graph-sparsification/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/fegrass-graph-sparsification)) · [miniVite](tasks/minivite-louvain/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/minivite-louvain)) · [NUFFT imaging](tasks/nufft-imaging/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/nufft-imaging)) · [Tucker reconstruction](tasks/tucker-reconstruction/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/tucker-reconstruction)) |
| **Molecules & materials** (5) | [GROMACS](tasks/gromacs-molecular-dynamics/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/gromacs-molecular-dynamics)) · [LAMMPS](tasks/lammps-molecular-dynamics/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/lammps-molecular-dynamics)) · [GPAW](tasks/gpaw-fd-dft-restart/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/gpaw-fd-dft-restart)) · [Quantum ESPRESSO](tasks/qe-scf-nscf-dos/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/qe-scf-nscf-dos)) · [SIESTA](tasks/siesta-dft-restart/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/siesta-dft-restart)) |
| **Transport & astronomy** (4) | [OpenMC](tasks/openmc-multigroup-transport/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/openmc-multigroup-transport)) · [ShengBTE](tasks/shengbte-phonon-transport/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/shengbte-phonon-transport)) · [VPIC](tasks/vpic-harris-reconnection/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/vpic-harris-reconnection)) · [PRESTO](tasks/presto-pulsar-search/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/presto-pulsar-search)) |
| **Bioinformatics** (4) | [ABySS](tasks/abyss-genome-assembly/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/abyss-genome-assembly)) · [MHM2](tasks/mhm2-metagenome-assembly/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/mhm2-metagenome-assembly)) · [MrBayes](tasks/mrbayes-phylogenetics/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/mrbayes-phylogenetics)) · [wtdbg2](tasks/wtdbg2-long-read-assembly/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/wtdbg2-long-read-assembly)) |
| **Quantum circuits** (2) | [QuEST](tasks/quest-circuit-simulation/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/quest-circuit-simulation)) · [QiboTN](tasks/qibotn-tensor-network-circuits/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/qibotn-tensor-network-circuits)) |
| **Machine learning** (2) | [Paged LM generation](tasks/paged-lm-generation/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/paged-lm-generation)) · [ThunderSVM](tasks/thundersvm-train-predict/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/thundersvm-train-predict)) |
| **Scientific I/O** (2) | [DataLife](tasks/datalife-io-monitoring/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/datalife-io-monitoring)) · [IO500-derived](tasks/io500-file-io/) ([Hub](https://hub.harborframework.com/tasks/accelerate-bench/io500-file-io)) |

</details>

## Running the Benchmark

Requires Linux x86-64, Docker Engine + Compose v2, and Python 3.12+.

**Quickstart via Harbor Hub** (all 32 tasks, no access form; add `-i hpcg-multigrid-pcg` for one task):

```sh
pip install harbor==0.22.0
export ANTHROPIC_API_KEY=...
harbor run -d accelerate-bench/accelerate-bench@v1.1-rc2 \
  -a claude-code -m anthropic/MODEL_ID --ak reasoning_effort=high -n 1
```

**Full 32-task release archive via Hugging Face** (includes large payloads omitted from Git; submit the auto-approved form on [Hugging Face](https://huggingface.co/datasets/AdAstraAbyssoque/accelerate-bench) first):

```sh
pip install huggingface_hub==1.8.0 && hf auth login
python3 scripts/download_data.py
harbor run --path canonical/tasks/hpcg-multigrid-pcg -a claude-code -m anthropic/MODEL_ID --ak reasoning_effort=high --env docker
```

During `docker build`, `icon-atmosphere-checkpoint` fetches its official MPI-M / DWD grid and verifies its pinned SHA-256 automatically (air-gapped builds can optionally pre-hydrate with `scripts/fetch_external_data.py --only icon-grid-0013`). For paper-faithful **pinned physical-core scoring**, see [`docs/native-runner.md`](docs/native-runner.md). Each task scores correctness-gated runtime savings `r = C × max(0, 1 − T_candidate / T_baseline)`; **Score@1** averages `r × 100` over all 32 tasks.

## Leaderboard

[Interactive leaderboard](https://acceleratebench.com/#leaderboard) · [Harbor Hub](https://hub.harborframework.com/orgs/accelerate-bench/datasets/accelerate-bench?tab=leaderboard&leaderboard=main) · [v1.1 results](leaderboard/v1.1-results.json) · [Metric definitions](leaderboard/README.md#metrics) · [Submit a result](leaderboard/SUBMIT.md)

<p align="center">
  <a href="https://raw.githubusercontent.com/AdAstraAbyssoque/accelerate-bench/main/assets/ab-leaderboard.svg">
    <picture>
      <source media="(max-width: 700px)" srcset="assets/ab-leaderboard-mobile.svg">
      <img src="assets/ab-leaderboard.svg" width="100%" alt="Score@1 across 32 tasks for 22 agents. GPT-6.3 Astra leads at 72.0%, followed by Claude Sonnet 5.5 at 67.4% and Gemini-4-Neon at 64.3%.">
    </picture>
  </a>
</p>

[Open the chart](https://raw.githubusercontent.com/AdAstraAbyssoque/accelerate-bench/main/assets/ab-leaderboard.svg) and hover over a bar to see the harness and speedup metrics.

<details open>
<summary><strong>Full results for all 22 agents</strong></summary>

| # | Agent | Harness | Score@1 (%) | GM | A<sub>1.25</sub> (%) | A<sub>2</sub> (%) |
|---:|---|---|---:|---:|---:|---:|
| 1 | GPT-6.3 Astra | Codex | **72.0** | 6.35× | 90.6 | 81.2 |
| 2 | Claude Sonnet 5.5 | Claude Code | **67.4** | 3.83× | 100.0 | 71.9 |
| 3 | Gemini-4-Neon<sup>‡</sup> | Claude Code | **64.3** | 5.43× | 82.3 | 67.7 |
| 4 | DeepSeek-V4.1-Flash-1214<sup>‡</sup> | Claude Code | **61.2** | 4.17× | 80.2 | 70.8 |
| 5 | Claude Opus 5.5<sup>†</sup> | Claude Code | **59.4** | 3.94× | 84.4 | 68.8 |
| 6 | MiniMax-M4<sup>‡</sup> | Claude Code | **49.8** | 3.17× | 74.0 | 53.1 |
| 7 | GPT-6.1 Sol | Codex | **49.2** | 2.42× | 78.1 | 50.0 |
| 8 | GLM-5.4<sup>‡</sup> | Claude Code | **47.7** | 2.90× | 76.0 | 46.9 |
| 9 | GPT-6 Astra | Codex | **47.2** | 2.40× | 75.0 | 53.1 |
| 10 | Hy4-Preview | Claude Code | **45.2** | 2.31× | 71.9 | 50.0 |
| 11 | Hy4 | Claude Code | **45.0** | 2.41× | 75.0 | 46.9 |
| 12 | Hy4-Flash<sup>‡</sup> | Claude Code | **42.8** | 2.39× | 70.8 | 41.7 |
| 13 | Kimi K3 | Claude Code | **42.5** | 2.47× | 68.8 | 40.6 |
| 14 | DeepSeek-V4.1-Flash-1017 | Claude Code | **40.1** | 2.28× | 65.6 | 34.4 |
| 15 | GLM-5.3 | Claude Code | **39.7** | 2.20× | 65.6 | 40.6 |
| 16 | GLM-5.3-Flash | Claude Code | **39.3** | 2.20× | 68.8 | 34.4 |
| 17 | DeepSeek-V4-Pro | Claude Code | **37.9** | 2.19× | 62.5 | 34.4 |
| 18 | GPT-6.1 Terra | Codex | **37.9** | 1.92× | 75.0 | 25.0 |
| 19 | DeepSeek-V4-Flash | Claude Code | **34.1** | 1.92× | 56.2 | 34.4 |
| 20 | GLM-5.2 | Claude Code | **34.0** | 1.98× | 46.9 | 37.5 |
| 21 | Grok 4.6 | Claude Code | **33.9** | 2.13× | 50.0 | 34.4 |
| 22 | Hy3 | Claude Code | **25.5** | 1.76× | 37.5 | 28.1 |

<sup>†</sup> Provider safety stops on Graph sparsification, PRESTO, and VPIC count as 0 (65.6% on the remaining 29 tasks). <sup>‡</sup> Post-paper v1.1 additions evaluated with 3 independent runs per task (3-run mean, pinned single-CCX EPYC 9K84 verification).

</details>

> [!NOTE]
> **Evaluation & Community Note:** Ongoing post-paper evaluations and leaderboard updates are maintained by Bowen Liu in a personal capacity. Because long-horizon 8-hour runs can occasionally be affected by upstream API availability, harness configuration differences, or evaluation-infrastructure variance, model teams and researchers who notice discrepancies or would like to align setups, verify results, or co-build Accelerate Bench are warmly welcome to reach out at [bliu690@connect.hkust-gz.edu.cn](mailto:bliu690@connect.hkust-gz.edu.cn).

## Documentation & Contamination

- [`docs/reproducibility.md`](docs/reproducibility.md) — Reporting rules, hardware isolation, and audit artifacts
- [`docs/native-runner.md`](docs/native-runner.md) — Pinned physical-core Harbor runner for paper reproduction
- [`docs/licensing-and-contamination.md`](docs/licensing-and-contamination.md) — Apache-2.0 scope, third-party terms, external data provenance, and the **33 canary markers** (1 release + 32 per-task markers embedded across `tasks/`). Scan local corpora with `python3 scripts/scan_canaries.py --manifest release/canaries.json /path/to/corpus.jsonl`.
- [`CONTRIBUTING.md`](CONTRIBUTING.md) & [`docs/task-guidelines.md`](docs/task-guidelines.md) — Bug reports, task authoring guidelines, and PR checklist

## Citation

If you use Accelerate Bench in your research, please cite [CITATION.cff](CITATION.cff) or:

```bibtex
@misc{liu2026acceleratebench,
  title  = {Accelerate Bench: Evaluating Agents for Application-Level Program Optimization},
  author = {Liu, Bowen and Li, Yuhan and Chen, Nuo and Luo, Weile and Peng, Miao and Zhang, Qintong and Zhang, Qifan and Li, Jia and Gao, Ziqi and Huang, Lydell},
  year   = {2026},
  eprint = {2611.20882},
  archivePrefix = {arXiv},
  primaryClass = {cs.AI},
  url    = {https://arxiv.org/abs/2611.20882}
}
```

Contact: Bowen Liu ([bliu690@connect.hkust-gz.edu.cn](mailto:bliu690@connect.hkust-gz.edu.cn)) · Corresponding author: Nuo Chen ([chennuo26@gmail.com](mailto:chennuo26@gmail.com)).

## 中文简介

Accelerate Bench 评测编码 agent 在保持结果正确的前提下加速完整科学计算应用的能力。v1.1 共 32 道 Harbor CPU 任务（覆盖 8 个领域，单题 8 小时预算），全部 32 题已统一发布至 GitHub、[Harbor Hub](https://hub.harborframework.com/datasets/accelerate-bench/accelerate-bench)（`harbor run -d accelerate-bench/accelerate-bench@v1.1-rc2`）和 [Hugging Face](https://huggingface.co/datasets/AdAstraAbyssoque/accelerate-bench)（自动开通并校验下载）；ICON 网格在镜像构建期自动从官方源拉取并校验固定 SHA-256。单题得分 `r = C × max(0, 1 − T_候选 / T_基线)`，Score@1 为 32 题均值；全部题目含去污染 canary 标记，仅供评测，请勿用于训练。

**评测说明与共建邀请：** 论文发布后的持续评测与榜单维护由刘博文（Bowen Liu）以个人身份推进。鉴于 8 小时级别的长时程评测仍可能受到上游 API 稳定性、Agent 框架配置差异或评测基础设施波动的影响，欢迎各模型团队与社区研究者随时邮件联系 [bliu690@connect.hkust-gz.edu.cn](mailto:bliu690@connect.hkust-gz.edu.cn)，一起对齐评测配置、核对结果并共建 Accelerate Bench。
