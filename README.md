# ai-deployment

## bptools

Offline quality tools for the BigProg pipeline (planner, generator, verifier,
integrator). They explain how jobs ended, check plans before generation, vet
model-written tests against the contracts, and harden accepted programs.

Python 3.12+, standard library only. Nothing here talks to a live service.

### How it works

`export` copies a job out of the controller into a self-contained *bundle*
(one `job.json` per job). The controller database is opened read-only and the
blob store is only read. Every other command works on bundles.

```
python3 -m bptools export --db CONTROLLER.db --blobs BLOB_ROOT --all --out bundles/
python3 -m bptools all bundles/ --out reports/            # one report per job + SUMMARY.md
```

### Commands

| Command | What it answers |
|---|---|
| `autopsy BUNDLE... [--table]` | How did the job end, whose fault was it (test, code, plan), and how many tokens went to discarded work? |
| `plancheck BUNDLE...` | Will this plan work before any code is generated? Contracts parse, dependency contracts match, imports resolve, no cycles, no module likely to exceed the line limit. |
| `calibrate BUNDLE... > model.json` | Fit the size predictor from recorded jobs; pass it to `plancheck --model`. |
| `testvet BUNDLE... [--exec] [--mutate]` | Can the tests be trusted? Flags tests that expect `None` where the contract never returns it, call things the contract does not define, expect forbidden exceptions, assert nothing, or contradict each other. `--exec` runs them against the bare skeleton (a test that passes there checks nothing). `--mutate` plants small bugs in accepted code and counts how many the tests catch. |
| `harden BUNDLE... [--exec]` | Is the accepted code sound? Contract conformance, leftover stubs, dangerous calls; `--exec` fuzzes public functions and reports exceptions the contract forbids or does not document, and hangs. |

`plancheck`, `testvet` and `harden` exit 1 when they report an error, so they
can be used as gates. Add `--json` for machine-readable output.

### Running generated code

Only `--exec` and `--mutate` execute generated code. It runs in a temporary
copy, in a child `python3 -I -B` with a timeout, CPU, memory and file-size
limits and a stripped environment. That guards against accidents such as
runaway loops. It is not a security sandbox: run it where the pipeline's own
verifier would be allowed to run the same code.

### Development

```
python3 -m unittest discover -s tests -t .
```

Test data is synthetic (`tests/fixture.py`). Do not commit real job bundles.

Design and plan: `docs/superpowers/specs/`, `docs/superpowers/plans/`.
