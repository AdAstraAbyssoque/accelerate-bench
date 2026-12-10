# Release layout and integrity

The code repository contains browsable human-readable task definitions and verifier scripts under [`tasks/`](../tasks/) (with embedded canary markers and large binary/archive payloads omitted to keep git clones fast), the downloader and native Harbor runner under [`scripts/`](../scripts/), and provenance records and frozen manifests under [`release/`](../release/). The complete controlled task assets (including upstream source tarballs, model weights, Ubuntu `.deb` bundles, and large scientific input grids) are delivered as Harbor task packages by the [Hugging Face dataset](https://huggingface.co/datasets/AdAstraAbyssoque/accelerate-bench). The exact archive name, size and SHA-256 are pinned in [`release/data-release.json`](../release/data-release.json).

The archive contains benchmark `v1.1-rc1`, a packaging and Harbor compatibility release candidate on top of paper benchmark v1.1 (no changes to task prompts, source code, workloads, correctness checks or scoring). Version 1.1 starts from task source `20261010-v5-timing3`; for four tasks, the files that changed for v1.1 are taken from the task packages used in the v1.1 runs:

- `mhm2-metagenome-assembly`: task version 1.1.1, with a revised statement, revised correctness checks and the updated reference source archive;
- `fluidity-heat-checkpoint`: the output parser accepts all valid VTK appended encodings, and the Ubuntu packages the task depends on are bundled in `.fluidity-ppa/` instead of being installed from the online PPA;
- `su2-transonic-euler`: verifier time limit 14,000 s instead of 3,600 s, with command timeouts reported as evaluation errors;
- `io500-file-io`: the system-call trace parser accepts restarted `wait4` records, and strace runs with `--seccomp-bpf`.

On top of v1.1, `v1.1-rc1` applies packaging and Harbor `task.toml`/Compose compatibility fixes across 10 tasks:

- `nemo-lock-exchange`: deleted the broken empty `tests/docker-compose.yaml` sidecar stub (`harbor-docker-egress-control-sidecar`);
- `tucker-reconstruction`: removed `environment.docker_image = ""` from `task.toml` and `pull_policy: never` from `environment/docker-compose.yaml`, and stripped stale internal flags from `[metadata]`;
- 9 tasks missing `build_timeout_sec` (`abyss-genome-assembly`, `lammps-molecular-dynamics`, `openfoam-cavity-piso`, `qibotn-tensor-network-circuits`, `quest-circuit-simulation`, `su2-transonic-euler`, `thundersvm-train-predict`, `tucker-reconstruction`, `wtdbg2-long-read-assembly`): added `build_timeout_sec = 3600` to `[environment]` and `[verifier.environment]`;
- 6 tasks (`lammps-molecular-dynamics`, `openfoam-cavity-piso`, `qibotn-tensor-network-circuits`, `quest-circuit-simulation`, `thundersvm-train-predict`, `tucker-reconstruction`): removed legacy `replay_apt`/`replay_pip` keys and moved top-level `[security]`/`[public_judge]` sections under `[metadata]`.

The HF archive includes 32 task packages with 3,771 embedded canonical files (down from 3,772 in v1.1 due to removing `nemo-lock-exchange/tests/docker-compose.yaml`). Besides the task packages and `canonical/manifest.json`, it contains only release notices: a README, licenses and third-party notices, citation metadata and the contamination markers. Two ICON grid destinations are hydrated from the original official source and checked against their frozen hashes, giving the complete 3,773-file task tree. Instructions, reference software, private judges, fixtures and scoring remain part of that tree. A judge's private execution role is distinct from whether its source is distributed.

The downloader verifies the whole archive, the embedded canonical manifest, every included task file's content/size/mode and the complete directory inventory. It rejects links, special members, traversal, duplicate entries, missing or unexpected canonical files, and drift in hashes or modes. It verifies through a temporary directory, exclusively creates the destination and links verified regular files without replacing destination entries. Existing `canonical/tasks/` directories are preserved, including concurrent creation. A filesystem error during installation leaves the partial destination for inspection and reports failure. Its `--verify-only` option performs full verification without installing.

Canary markers are embedded across all 32 GitHub task directories under [`tasks/`](../tasks/) and in release sidecars under [`release/contamination/tasks/`](../release/contamination/tasks/) (indexed in [`release/canaries.json`](../release/canaries.json)). The pinned Hugging Face canonical archive (`canonical/tasks/`) remains byte-identical to `v1.1-rc1`, so task checksums, prompts, correctness gates and scores are unchanged. [CONTAMINATION_NOTICE.md](CONTAMINATION_NOTICE.md) describes their purpose and limits.

## Component terms

The repository's Apache-2.0 license applies to author-owned project code and tools. Original third-party notices remain in task sources and archives. [THIRD-PARTY-RESOLUTIONS.json](../release/THIRD-PARTY-RESOLUTIONS.json) supplements the initial filename-based inventory; an `unknown` inventory label is a classification gap, not a replacement license or a finding that use is forbidden.

- ABySS retains its original GPL-derived, non-commercial terms and complete notices. It is not relicensed as Apache-2.0; nested dependencies retain their own terms.
- ICON retains its BSD-3-Clause code notice, REUSE assignments and mixed component license texts. The separate grid is obtained from its official source rather than inferring a data redistribution license from the code license.
- FINUFFT, xsimd and xtl retain their separately rooted vendor notices. Benchmark integration and preprocessing wrappers are distinguished from those vendor trees in the provenance inventory.
- HPL acknowledgements, other mixed/copyleft notices and SmolLM2 model cards/notices remain with their components.
- The Ubuntu packages bundled with Fluidity keep their Debian copyright files. Fluidity, Zoltan, Spud and supermesh are LGPL or GPL licensed; the corresponding source packages are published in the dataset as `third-party-sources/fluidity-ppa-sources.tar`.

[DATA-PROVENANCE.md](DATA-PROVENANCE.md) records the official data sources, attribution and exact payload hashes. Access-use commitments on HF do not replace the existing component licenses. Downloaded archive bytes and notices should be retained together when redistributing material under the applicable terms.
