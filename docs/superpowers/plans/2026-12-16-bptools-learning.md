# bptools Learning Loop Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn finished jobs into evidence-weighted lessons, gates, a parts library and rule candidates, all offline.

**Architecture:** New modules beside the existing tools. `memory.json` stores per-job facts only; statistics are derived on load, so learning is idempotent. Everything reads bundles and writes only inside the memory directory.

**Tech Stack:** Python 3.12+ standard library.

**Spec:** `docs/superpowers/specs/2026-12-16-bptools-learning-design.md`

## Global Constraints

- Standard library only; controller opened read-only; writes only under `--memory`.
- No job data, host names or addresses in the repository.
- No generated code is executed by `learn`, `brief`, `gate`, `library` or `propose`.
- Thresholds: demote at fired ≥ 4 jobs, implicated 0, accepted share ≥ 0.75; promote at implicated ≥ 2 and implicated > accepted; briefing lists at most 6 lessons and 2 library parts (3,000 characters of contracts).

## Review Focus

- Learning the same job twice changes nothing (`test_learn_is_idempotent`).
- A running job is skipped and learned once it finishes (`test_in_progress_jobs_wait`).
- An empty or missing memory directory works for every command (`test_empty_memory`).
- A corrupt `memory.json` stops with a one-line error, never overwrites (`test_corrupt_memory_is_not_overwritten`).
- A briefing is appended once, however often `brief` runs (`test_brief_is_appended_once`).

---

### Task 1: Variants, fingerprints, size samples
**Files:** modify `bptools/testvet.py`, `bptools/plancheck.py`, `bptools/autopsy.py`; tests in existing test files.
**Produces:** `finding_key(f) -> str` in `findings.py` (`rule` or `rule/variant` from `data["variant"]`); identity findings carry variant `getattr` or `direct`; `testvet(bundle, learned=None)`; `assert_fingerprints(test_text, apis) -> dict[test_name, list[str]]`; `plancheck.samples(bundle) -> list[[features, lines]]`, `fit(samples) -> dict`; autopsy report key `size_rejected_paths`.

### Task 2: Memory and evidence
**Files:** `bptools/memory.py`, `tests/test_memory.py`
**Produces:** `Memory.load(dir)`, `.save()`, `.learn(bundle) -> bool`, `.stats() -> dict[key, {fired, accepted, blocked, implicated}]`, `.effective(findings) -> list[Finding]`, `.proven() -> list[key]`, `.trend() -> dict`, `.size_model()`, `.is_learned(job_id)`; `learn_from_controller(memory, db, blobs) -> list[job_id]`.

### Task 3: Library
**Files:** `bptools/library.py`, `tests/test_library.py`
**Produces:** `Library(dir)`, `.add(bundle) -> list[key]`, `.match(bundle) -> dict[path, {"reuse": key | None, "examples": [key]}]`, `.relevant(text, k) -> list[part]`, `.examples(contract_text, k) -> list[part]`, `contract_key(text) -> str`.

### Task 4: Briefing and gates
**Files:** `bptools/brief.py`, `bptools/gate.py`, `tests/test_brief_gate.py`
**Produces:** `briefing(memory, library=None, request_text="") -> str`; `apply_to_request(request: dict, text) -> dict`; `plan_gate(bundle, memory, library=None) -> dict`; `test_gate(bundle, memory) -> dict`.

### Task 5: Rule candidates
**Files:** `bptools/propose.py`, `tests/test_propose.py`
**Produces:** `propose(memory, bundle) -> list[candidate]` (called from `learn`), `decide(memory, cid, verdict, text=None)`, `render_candidates(memory) -> str`.

### Task 6: CLI, report, README
**Files:** `bptools/__main__.py`, `README.md`, `tests/test_cli.py`
Commands: `learn --memory DIR (--db DB --blobs ROOT | BUNDLE...)`, `brief --memory DIR [--request FILE] [--out FILE]`, `gate plan|tests BUNDLE --memory DIR`, `library match|examples`, `candidates --memory DIR`, `decide --memory DIR ID accept|reject [--text T]`. `learn` rewrites `REPORT.md` and `CANDIDATES.md`.

### Task 7: Proof and hand-off
- [ ] Learn over the recorded jobs on the controller node; compare lessons with the known blocks; fix gaps with regression tests.
- [ ] Draft the live-wiring work orders and post them for review (outside this repository).
