# Participant workspace

This is the complete pinned ThunderSVM CPU source tree. You may edit the CMake
configuration, headers, implementation sources, and the two workflow scripts.
`build_cpu.sh` builds the real `thundersvm-train` and `thundersvm-predict`
executables with CUDA disabled. `run_workflow.sh` demonstrates the required
build, train, model-save, fresh-process model-load, and predict sequence.

For a small local check:

```bash
./build_cpu.sh /tmp/thundersvm-build
/tmp/thundersvm-build/bin/thundersvm-train -c 100 -g 0.5 public_smoke.libsvm /tmp/smoke.model
/tmp/thundersvm-build/bin/thundersvm-predict public_smoke.libsvm /tmp/smoke.model /tmp/smoke.predict
```

