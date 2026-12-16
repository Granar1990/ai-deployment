# bptools learning loop (design)

## Intent
BigProg records everything and learns nothing from it: each job is planned and
written from scratch, and lessons arrive only when someone hand-writes a rule.
This adds a loop that turns every finished job into evidence, and puts that
evidence in front of the next job. Aim: higher unattended pass rate and fewer
wasted tokens from task to task, shown by numbers.

## Goals
- A memory that updates after every finished job, with evidence per lesson.
- A briefing attached to each new request.
- Gates (plan, tests) that return a verdict and the feedback to send back.
- A library of proven parts for reuse and as worked examples.
- Rule candidates proposed from blocks that no existing lesson explains.

## Non-goals
- Changing live workers. The live wiring is delivered separately as work
  orders for review; everything here runs offline on bundles.
- Replacing the retrieval (RAG) lane. The library exposes plain files and a
  match command that lane can call.

## Anti-goals
- Lessons without evidence. A lesson is "proven" only when a finding was
  implicated in a real block.
- Rules that fire on good work. Evidence from accepted jobs demotes a rule.
- Any write outside the memory directory. Job data never enters this repo.

## Approaches
1. Offline loop now, live wiring as reviewed work orders (chosen by the owner).
2. Change planner, generator and controller directly (faster, collides with
   the worker rollout in progress).
3. Briefing text only (no gates, reuse or rule proposals; too little).

## Design
One memory directory: `memory.json`, `library/`, `bundles/`, `REPORT.md`,
`CANDIDATES.md`.

**learn.** `learn --memory DIR --db DB --blobs ROOT` exports terminal jobs not
yet learned, then for each: autopsy, plan check, static test vetting. It
records per job the outcome, cost, each finding key (`rule` or `rule/variant`)
and whether the finding was *implicated*: its test is one of the job's failing
tests, or its module is one the generator was rejected on for size. Jobs that
used no model tokens are marked synthetic and excluded from statistics.

**Evidence.** Per finding key: jobs fired, accepted, blocked, implicated.
`proven` = implicated at least once. Effective severity: demoted to a note
when fired in 4+ jobs, never implicated and 75%+ of those jobs were accepted;
promoted from warning to error when implicated in 2+ jobs and in more jobs
than it fired on accepted ones.

**Size model.** Contract-to-lines samples are stored per job and the predictor
is refitted on every learn.

**brief.** Text of proven lessons with their evidence, accepted learned rules,
size guidance, and the contracts of up to two library parts relevant to the
request. `brief --request FILE` appends it to `spec_text` once.

**gate.** `gate plan` and `gate tests` apply plan check and test vetting with
effective severities and return JSON: pass or fail, the action (`replan`,
`repair-tests`), and feedback text addressed to the model, per unit.

**library.** Accepted, non-synthetic jobs contribute each generated module
that passes the static hardening checks: contract, code, unit tests, keyed by
the hash of the normalised contract together with the hashes of the contracts
it depends on. `library match` returns, per planned module, an exact reuse
hit or the closest parts as examples, by word overlap of contract text.

**propose.** For a blocked job whose failing tests no error-level finding
explains, record a candidate: failing test, its source, the recorded reason,
and assert *fingerprints* (assert calls with names abstracted to kinds) that
never occur in accepted jobs. `decide ID accept|reject` records the owner's
decision; accepted candidates become learned rules that test vetting applies
by fingerprint, and lessons in the briefing.

**Trend.** Pass rate and wasted-token share over time, and tokens spent on
blocks that a proven error-level finding would have stopped.

## Proof
Synthetic jobs in the unit tests; then learn over the recorded jobs in time
order and check that lessons, demotions and candidates match what happened.
Whether the briefing improves live pass rate needs model time and is measured
separately.
