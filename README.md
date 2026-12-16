# ai-deployment

## bptools

Offline quality tools for the BigProg pipeline (planner, generator, verifier,
integrator). They explain how jobs ended, check plans before generation, vet
model-written tests against the contracts, and harden accepted programs.

Python 3.12+, standard library only. Nothing here talks to a live service.

### How it works

`export` copies a job out of the controller into a self-contained *bundle*
(one `job.json` per job). The controller database is copied and the copy is read, so the live files are never opened; the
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

### Learning from job to job

`learn` turns every finished job into evidence and keeps it in a *memory
directory* of your choosing (outside this repository). Run it after each job,
or on a timer; a job is learned once and running jobs are left for later.

```
python3 -m bptools learn --memory MEM --db CONTROLLER.db --blobs BLOB_ROOT
python3 -m bptools brief --memory MEM --request request.json --out request.briefed.json
python3 -m bptools gate plan  BUNDLE --memory MEM      # JSON verdict: pass, or fail with action "replan"
python3 -m bptools gate tests BUNDLE --memory MEM      # JSON verdict: pass, or fail with action "repair-tests"
python3 -m bptools library match BUNDLE --memory MEM   # exact reuse hits and worked examples
python3 -m bptools candidates --memory MEM
python3 -m bptools decide --memory MEM C-1a2b3c4d accept --text "the lesson, as one sentence"
```

| Piece | What it does |
|---|---|
| Memory (`memory.json`) | Per job: outcome, cost, which checks fired, and whether a check *pointed at the thing that blocked the job* (its test is one of the failing tests, or its module was rejected for size). |
| Evidence | A check that pointed at a real block is a *proven lesson*. A check that fires in 4+ jobs, never points at a block, and mostly fires on accepted jobs is silenced. A check that fires in 6+ jobs without ever pointing at a block, and no more often on blocked jobs than jobs block anyway, is also silenced. A warning that pointed at 3+ blocks, more often than it fired on accepted jobs, becomes blocking. |
| Size model | Refitted from every generated module, including the ones rejected for length, once there are 12 samples. |
| Briefing | Up to six proven lessons with their evidence, plus the contracts of up to two library parts relevant to the request, appended once to the request's `spec_text`. Empty until something is proven. |
| Gates | The plan check and test vetting with evidence-adjusted severities; JSON verdict with the action (`replan`, `repair-tests`) and feedback text per file. |
| Library (`library/`) | Every module of an accepted job: contract, code and its tests, keyed by the contract plus the contracts it depends on. An exact key match means the same part was built and accepted before. |
| Rule candidates (`CANDIDATES.md`) | A block no blocking check explained is recorded with the failing test and any assertion shape never seen in an accepted job. Nothing is applied until `decide ... accept`; an accepted rule is then vetted like any other and earns or loses its standing by evidence. |
| `REPORT.md` | Pass rate over time, tokens on discarded work, evidence per check, blocked jobs and what pointed at them. |

`gate` exits 0 whenever it produced a verdict; read the verdict from the JSON. Any
non-zero exit means no verdict (2: bad input, 3: internal error), and a caller
should then carry on as if the gate were absent.

Jobs that used no model tokens are treated as synthetic and kept out of the
statistics and the library. The memory directory holds job data: keep it out
of version control.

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
