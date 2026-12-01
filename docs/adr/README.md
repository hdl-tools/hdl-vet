# Decision records

A decision record states one design area and the decisions in it. Each record holds the reason for each decision, so that a reader of the code can find it.

A comment `# ADR-NNNN D<n>` in the code points to decision n of record NNNN. The line `Where:` of a decision names the files that point to it. The file `tests/docs/test_adr.py` states the rules for the records and the pointers.

| File | Title |
| --- | --- |
| `0001-cli-project-defaults.md` | The command line and the project file defaults |
| `0002-pyslang-lazy-import.md` | The slang adapter is imported late |
| `0003-doubt-is-never-a-pass.md` | A doubt is never a pass |
| `0004-equiv-yosys-invocation.md` | How the equivalence check calls Yosys |
| `0005-signoff-acceptance.md` | What the sign-off accepts |
| `0006-ops-plan-commit-and-rollback.md` | The plan, the commit and the rollback of an operation |
| `0007-ops-additions-of-a-run.md` | Wires that a run adds |
| `0008-postcondition-checks.md` | Post-condition checks |
| `0009-override-net-one-per-net.md` | One override for each net |
| `0010-path-spelling-and-case.md` | Path spelling and case |
| `0011-adapter-load-cache.md` | The load cache of the adapter |
| `0012-adapter-header-registration.md` | Header registration in the adapter |
| `0013-adapter-diagnostics.md` | Diagnostics of the adapter |
| `0014-adapter-interface-probe.md` | The interface probe of the adapter |
| `0015-lost-drivers-cost.md` | The cost of the search for lost drivers |
| `0016-test-corpus-build.md` | The build of the test corpus |
| `0017-wheel-smoke-check.md` | The smoke check of the wheel |
| `0018-fuzz-generator-rules.md` | Rules of the fuzz generator |
