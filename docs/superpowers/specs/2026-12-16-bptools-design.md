# bptools: offline quality tools for the BigProg pipeline (design)

## Intent
BigProg (planner, generator, verifier, integrator) should build larger programs
unattended and its results should be trustworthy. The recorded job history shows
the limits today are the tests the model writes for itself, units that turn out
too large, and slow manual triage of blocked jobs. `bptools` gives the pipeline
checks for each of those, proven offline before anything is wired in.

## Goals
- Vet model-written tests before code is judged against them.
- Check a plan before generation is paid for.
- Explain any job (and the whole history) in one report.
- Harden accepted programs with static checks and fuzzing.
- Run entirely offline on exported job data: no model time, no live service touched.

## Non-goals
- Scorecard, held-out reference suites, thermal governor, second model lane
  (owned by the next-phase plan).
- Wiring into the live pipeline. That is a later step through the normal
  work-order and review route.

## Anti-goals
- Any write to the controller database or blob store (export opens both read-only).
- Job data, host names or addresses committed to this repository (it is public).
- Third-party dependencies. Python 3.12+ standard library only.

## Approaches
1. Offline toolkit in this repo, written directly (chosen: owner said "build
   everything"; costs no model time, cannot disturb running jobs).
2. Specs plus held-out tests, built by the mesh through work orders (kept the
   local-authorship rule but competes for the thermal budget; days, not hours).
3. Patches inside the live workers (fastest effect, but unproven checks in the
   live path and collides with the rollout in progress).

## Design
One package, `bptools`, one CLI: `python3 -m bptools <command>`.

**Bundle.** `export` reads the controller DB (sqlite `mode=ro`) and the
content-addressed blob store and writes one directory per job: `job.json`
(job row, units, attempts, events, deps) plus decoded blobs (request, plan with
skeleton and acceptance tests, unit specs with contracts, results with files).
Every other command reads only bundles.

**autopsy.** Per job: plan summary, per-unit timeline, tokens spent and tokens
wasted on rejected attempts, block reason mapped to a category
(`acceptance_suspect`, `no_blame`, `repair_cap`, `size_limit`, `never_planned`,
`other`) and a fault side (test, code, plan, infrastructure, unknown).
`--table` aggregates over many bundles. Output: Markdown and JSON.

**plancheck.** Static, on plan and unit specs: contract skeletons parse;
dep contracts match the dependency's own contract; imports between modules
resolve to names the target contract defines; no import cycles; declared
dependencies agree with imports; module/function name shadowing; size risk
(predicted lines against `max_lines`, with a predictor that `calibrate` fits
from recorded contract-to-result pairs).

**testvet.** Static rules on unit and acceptance tests against the contracts:
expects `None` where the contract never returns it; calls names or arities the
contract does not define; expects an exception the contract says is never
raised; tests with no assertion; identity assertions on re-exported names;
the same call asserted equal to two different literals. With `--exec`:
skeleton run (tests that pass on the bare skeleton are vacuous) and mutation
run on accepted code (kill rate, surviving mutants per module).

**harden.** On accepted programs: static checks (bare except, mutable
defaults, eval/exec/shell use, public names and signatures match the contract)
and, with `--exec`, fuzzing of public functions from their annotations,
flagging exceptions the contract does not document and hangs.

**Executing generated code.** Only with `--exec`, in a temporary copy, in a
child `python3 -I -B` with a timeout, CPU and memory limits and a stripped
environment. This limits accidents; it is not a security sandbox.

## Proof
Unit tests use a synthetic job built in the real schema, including
reproductions of the recorded failures (a test expecting `None` against a
float contract, an identity test on public names, an oversized unit). Then the
tools are run read-only against the recorded jobs on the controller node and
the findings compared with what actually blocked each job.

## Left to the builder
Module layout, heuristics' thresholds, mutation operators, report wording.
