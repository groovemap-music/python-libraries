# Coverage baseline and ratchet policy

The supported coverage matrix is `just setup` followed by `just coverage`. Setup provisions
the locked Python 3.14 workspace with every supported extra; coverage then runs the
non-integration test suite and measures the shared `common` namespace across both independently
published distributions.

This page records the policy, not a measurement. Test counts, per-distribution percentages and
deselected-test counts change with every commit, so a copy kept here goes stale; the current
numbers are whatever `just coverage` prints on the revision you are looking at, and CI uploads
the same report to Codecov. A repository contract test fails if this page states a floor that
disagrees with `pyproject.toml`, or if measured figures are written back into it.

The enforced floor is **93%**. It was set from the first baseline, which measured 93.39%. Coverage
reports retain two decimal places so drift is visible before it reaches the gate.

Both `just check` and the reusable CI workflow execute this aggregate coverage command. The
root `pyproject.toml` therefore makes a result below 93% fail locally and in CI, while
`codecov.yml` applies the same fixed project target to the uploaded report. Integration tests
remain a separate capability and do not change this non-integration baseline.

The same floor also applies to every measured file on its own. After the tests,
`scripts/check-per-file-coverage.py` reads the recorded data and fails on any file whose
coverage, rounded the way coverage.py rounds the total, is below `fail_under`. Without it a
well-covered workspace can carry one module far under the line: `src/common/config.py` once sat
at 72% while the aggregate read 96%, leaving the function that decides Neo4j TLS verification
untested.

Every workspace package also declares a package-local floor. A repository contract test reads
the workspace member list and rejects any package floor below the aggregate floor, so a local
override cannot quietly weaken the policy. A new workspace package must join the aggregate
`common` measurement and declare a floor at least as strict as the root before the contract can
pass.

The floor is a ratchet: raise it when sustained supported-matrix results justify a new baseline,
and update both package configurations, the fixed Codecov target, the contract constant, and
this evidence table together. Do not lower it to accommodate uncovered changes; add tests or
record an explicit reviewed policy decision with a newly measured baseline.
