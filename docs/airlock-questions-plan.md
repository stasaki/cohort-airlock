# airlock-questions: implementation plan

This document records the original implementation plan from November 2026. See the
[service README](../airlock-questions/README.md) for the implemented tools and the
[autonomous analysis plan](autonomous-analysis-plan.md) for the status of custom methods.

airlock-questions runs pre-specified association analyses on one cohort and releases checked
aggregates. The repository includes the engine, registry schema and synthetic examples.
Sites keep their own registries alongside their data (section 8).

The original design decisions included the following.
- `n` is reported exactly. Populations are named strata only, and a minimum n applies, which blocks
  differencing.
- A family is owned by a team or project, not by a person.
- `describe_question` returns support counts before anything is run.
- The R engine runs as a fresh subprocess for each call (v1).
- A withheld result returns only its reason category, never values.
- The ledger and the cache store specs and aggregate rows only, never individual-level data.
- The engine and the grammar are cohort-agnostic. The cohort lives only in a registry file.

## 1. Package layout

```
airlock-questions/
  server.py          MCP tools (section 5), the release path, caller identity
  engine.py          runs the R engine in a subprocess: input/output contract, time limit, errors (section 2)
  ledger.py          families, entries and BH over a family (SQLite)
  cache.py           released rows by key (SQLite)
  registry.py        loads a registry and validates it against the schema (structure only); registry_hash; data_hash
  r/engine.R         ported from the prototype: load_registry, prepare_data, canonical_spec, model_support,
                     support_counts, run_spec (unchanged model code)
  r/cli.R            reads one request (JSON on stdin), writes one response (JSON on stdout)
  r/release.R        the R half of the release check: cell scan against the source key values (counts only)
  registry/schema.json   ported; the grammar of a registry
  Dockerfile, requirements.txt, README.md
config/registries/toy_v0.json   example registry (synthetic toy cohort), also used by the tests and the demo
tests/test_questions_*.py       Python tests (section 7)
tests/questions/toy/            people.rds, visits.rds, make_toy_cohort.R (seeded synthetic cohort; outside
                                tests/data, so the airlock-stats equivalence fixtures stay as they are)
```

airlock-questions imports `airlock_core` the same way airlock-stats does. It does not import from
`airlock-stats/`.

## 2. The R engine as a subprocess

One request per process (`Rscript --vanilla r/cli.R`). Each call is a fresh R process, as decided. The server
does the following:
- writes the request to stdin;
- waits up to `QUESTIONS_TIMEOUT` (default 120 s), then kills the process group;
- reads exactly one JSON object from stdout.

stderr goes to the server log only. It is never returned, because R errors can quote data values.

Request:

```json
{"mode": "canonical" | "support" | "run",
 "registry": "/config/registry.json", "source_dir": "/data/...",
 "specs": [{"x": "...", "y": "...", "s": "none", ...}],
 "rules": {"min_cell": 10, "min_n_model": 50, "min_ordinal_level": 5, "digit_run": 6, "message_length": 160,
           "rules_hash": "..."}}
```

- `canonical`: validates the specs, resolves the defaults and computes `spec_id`, with no data access. It is
  used by `describe_question` and `declare_family`. A batch of specs goes in one process.
- `support`: canonical spec, then `support_counts` (complete cases and counts, no fit).
- `run`: canonical spec, then `run_spec`.

Response:

```json
{"ok": true,
 "results": [{"canonical": {...}, "spec_id": "...", "rows": [{...atlas schema, full precision...}],
              "counts": {"n": 0, "n_obs": 0, "n_events": 0, "x_levels": [..], "s_levels": [..],
                         "xs_cells": [..], "events": [..], "ordinal_levels": [..]},
              "cell_hits": {"n_exact": 0, "n_token": 0, "n_substring": 0, "n_name": 0},
              "warnings": ["..."]}],
 "engine": {"engine_hash": "...", "r_version": "...", "packages": {"lme4": "...", "survival": "...", "MASS": "..."}}}
```

On an error the response is `{"ok": false, "error_class": "invalid_spec" | "data" | "fit" | "internal",
"message": "..."}`. Only `invalid_spec` messages are written by the engine itself from registry ids, so only
those are returned to the caller. All other classes come back as a reason category, the same way
airlock-stats returns unexpected exceptions.

Notes:
- `canonical_spec` stays in R as the single source of `spec_id`. The Python side only checks the request shape
  against the grammar, which gives fast errors. That avoids two implementations whose `spec_id` could drift
  apart. A port to Python, checked for equality on the toy grid, is an option for later.
- `engine_hash` is the SHA-256 of the engine's R files together with the R version and the versions of the
  packages it loads. Rebuilding the image with newer packages therefore invalidates the cache.
- `data_hash` is computed by the server in Python, as the SHA-256 of each source file named in the registry. It
  is cached per file version (path, inode, size, mtime, ctime), as in the omics sidecar check. That way a cache
  lookup needs no R process.
- `prepare_data` reads the sources on every call, which takes about 2 s on ROSMAP-sized data. This is acceptable
  for v1, as decided.
- The engine never writes files. The container is read-only, with `/tmp` as tmpfs and `/data` read-only.

## 3. What comes from airlock_core

| Prototype (`core_stub.R`) | airlock_core today | To add to airlock_core |
|---|---|---|
| `rules()` with `rules_hash` | `settings` (`min_cell`, `id_columns`, `privacy_rules_files`) | `settings.analysis_rules()` (thresholds are floors, see section 9): `QUESTIONS_MIN_CELL` (10), `QUESTIONS_MIN_N` (50), `QUESTIONS_MIN_ORDINAL_LEVEL` (5), `DIGIT_RUN` (6), `MESSAGE_LENGTH` (160), and `rules_hash` over these values and the privacy rule files' contents |
| `check_output(rows, counts, context)` | `IdGuard` (`is_id`, `contains_id`, `text_has_id`, `mask`), `release.run_checked` (final ID check, safe errors, audit), `PrivacyRules` | `release.check_rows(rows, counts, *, columns, exempt, rules, guard)`. It returns `Verdict(passed, reason, hits)`. Checks: count thresholds (`n below minimum`, `cell below minimum`); each cell against the ID list (exact, token, substring, ID column name); digit runs outside the hash columns; numeric tokens in text cells; the column allowlist (`unexpected column`). The reason is one category, and the hit counts stay internal (logged, never returned). |
| `format_number(value, kind)` | `cells.sig` (4 significant digits) | `cells.format_number(value, kind)`: `count` as an integer, `estimate` as `%.5e`, `date` as `YYYY-MM-DD`, missing as empty |
| `sanitize_text(text)` | none | `cells.sanitize_text(text, max_length)`: digits become `#`, quotes are removed, whitespace is collapsed, the text is truncated. Applied by the server to `status_detail` and to warnings. |
| `cohort_ids()` | `IdGuard` over `Data/meta/sample_ids.txt` | Nothing new. The release check uses `IdGuard`, the same list as airlock-stats. In addition, the engine scans the rows against the registry's source key values (`r/release.R`) and returns only the hit counts. Either hit withholds the result. |
| `audit(event)` | `audit.AuditLog.write(tool, args, result, status)` (calls.jsonl) | Optional fields: `spec_id`, the canonical spec, `released`/`withheld`, and row hashes. The same file format, so one audit reader covers both servers. |
| `caller()` | Interactive project token for stats | `caller.ProjectTokens(file).project(authorization)` identifies the project by a separate questions token. Each server reads its own hash file. lab.sh passes `AIRLOCK_QUESTIONS_TOKEN` only to the enabled project's agent containers. |
| `rate_limit(caller, tool)` | none | Optional. v1 counts runs per project per day in the ledger database (`QUESTIONS_MAX_RUNS_PER_DAY`, off by default). |

airlock_core stays standard-library only. airlock-stats keeps its behaviour, and its equivalence test must stay
at 0 looser. The new functions get their own tests in `tests/test_core.py`.

Release path for every row (`run_question`, and `describe_question` for its counts):

1. Engine output.
2. `check_rows`, which combines the engine's cell hits with `IdGuard`.
3. If the check fails, a withheld row: `status = withheld`, the reason category, and every estimate and count
   empty.
4. `format_number` and `sanitize_text`.
5. Ledger and cache writes.
6. `run_checked` (the final ID check on the whole response text, safe errors, audit).

## 4. Cache and ledger storage

Where:
- Data lives in `QUESTIONS_STATE_DIR` (default `$LAB_STATE_DIR/airlock-questions`), mounted read-write into the
  container. It holds `ledger.sqlite`, `cache.sqlite` and `logs/calls.jsonl`.
- `Data/` stays read-only.
- The state directory holds aggregate results of real data, so it gets the same handling as the airlock-stats
  call log: not visible to agents, and backed up with the lab state.

Ledger (append-only):
- `families(id, owner_project, purpose, mode open|declared, created_at)`
- `declared_specs(family, spec_id)`
- `entries(family, spec_id, canonical_json, timestamp, caller_project, released_rows_json, p_full)`
- The same spec_id in a family counts once.
- `get_ledger` and `run_question` compute BH over the family's non-missing p on every read, withheld results
  included (they were tests too; their values are never shown).
- BH alone can lower an earlier row's adjusted p when a small p joins the family, so the spec's "a reported fdr can
  only stay the same or rise" does not hold for plain BH. In an open family each row reports the largest value it
  has had as the family grew (running maximum), which keeps that property. In a declared family, declared
  questions not yet asked count with p = 1, so every value shown is conservative for the whole declared family.
- The same question asked again in a family on another data version is refused; it needs a new family.
- Nothing is deleted. The ledger is the multiplicity record.

Cache:
- `cache(key, released_rows_json, p_full, withheld_reason, meta_json, created_at)`.
- `key = sha256(spec_id | data_hash | engine_hash | rules_hash)`.
- A hit is still written to the ledger and the audit log.
- Withheld results are cached as withheld.
- Entries are never overwritten. A change of data, engine or rules gives a new key.
- Retention: entries whose `data_hash` is no longer current are removed after 180 days (`QUESTIONS_CACHE_DAYS`).
  The ledger keeps the released rows anyway.

Not stored anywhere: data rows, IDs, residuals, fitted values, model objects, R stderr (it goes to the server
log only, as airlock-stats logs unexpected exceptions).

## 5. MCP server and container

Tools, as specified:
- `describe_registry()`: no data access.
- `describe_question(spec)`: canonical spec, then cache lookup, then support counts through the release path.
- `run_question(spec)`: needs `family`. Canonical spec, then cache, then the engine, then the release path, then
  ledger and cache.
- `declare_family(family, purpose, specs)`: canonical specs only.
- `get_ledger(family, format="table")`: no data access. `format="csv"` returns the same content as CSV, for an
  agent to save in its project.

Ledger export (for papers): `lab.sh questions ledger <project> [family...]` writes each family of the project to
`Projects/<project>/results/ledger/<family>.csv` and `<family>.json`. The files hold the family's purpose and mode,
and for each entry: the canonical spec, spec_id, the released rows with the current `n_tests` and BH-adjusted
`fdr`, `data_version`, `registry_version`, `engine_hash`, `rules_hash` and timestamps. Withheld entries appear with
their reason category only. The rows were already released, and the files go through the same final ID check
(`run_checked`) as every response. The export runs in a container of the airlock-questions image with no network,
like `lab.sh export`. It contains the caller's project, never a person.

The family owner is the caller's project. Family ids are namespaced by project
(`<project>/<name>`, e.g. `<project>/2026-11-25-personality`).

Container (`airlock-questions/Dockerfile`, following the airlock-stats pattern):
- Base image: `rocker/r-ver` at a pinned 4.4.x, with R packages from a dated Posit Package Manager snapshot:
  `jsonlite`, `openssl`, `survival`, `MASS`, `lme4`. Python 3 and `mcp` from `requirements.txt`.
- Build context is the repository root. The image copies `airlock_core/`, `airlock-questions/`, `config/profiles/`
  and `config/registries/`.
- The same settings as airlock-stats are required (`PRIVACY_PROFILE`, `TZ`, `ID_COLUMNS`, ...), plus
  `QUESTIONS_REGISTRY` (required; a container path, e.g. `/data/meta/registry.json` or
  `/app/registries/toy_v0.json`) and `QUESTIONS_SOURCE_DIR` (where the registry's source files are, under
  `/data`).
- `--read-only`, tmpfs `/tmp`, `--cap-drop all`, no-new-privileges, and the internal network only. Like
  airlock-stats, it runs as root inside rootless Podman, which is the host user outside; a USER in the image
  would map to a sub-UID that may not read the data and would own the state files.
  The R subprocess inherits all of this, so it has no outside network.
- `lab.sh questions up|down|restart|status|logs`, parallel to `stats`: container `$QUESTIONS_NAME` (default
  `airlock-questions`) on `QUESTIONS_NET` at `QUESTIONS_IP`.
- lab.sh adds an MCP server key `"questions"` to each project's MCP configs, with the header
  `Authorization: Bearer ${AIRLOCK_QUESTIONS_TOKEN}`. Each project needs a one-time enable step (`lab.sh questions enable <project>`). That step
  creates the project's token (`python -m airlock_core.caller add`), keeps it under `LAB_STATE_DIR` (not visible
  to agents), and lab.sh passes it as `AIRLOCK_QUESTIONS_TOKEN` to that project's agent containers only. The
  token is never written into `Projects/` or the generated agent settings. Checked on
  the deployment host: Claude Code (`${VAR}` in `.mcp.json` headers) and Codex (`bearer_token_env_var`) work;
  Antigravity (agy) does not expand the variable, so agy gets no questions server (decided 2026-11-30). Codex
  shell snapshots, which can retain the token, are turned off by lab.sh.

## 6. Synthetic cohort and demo

- `src/make_toy_cohort.R` is ported to `tests/questions/toy/make_toy_cohort.R`. It is seeded (400 people,
  two sites, 6 years of follow-up, planted effects), and its output `people.rds` and `visits.rds` (about 40 KB)
  is committed, like the other R fixtures.
- `config/registries/toy_v0.json` is the toy registry, unchanged except for its location. Its column names and
  codings differ from ROSMAP on purpose.
- The same cohort is the demo cohort for #T8 (`demo/`): airlock-stats can describe its files, and
  airlock-questions can answer questions on it.

## 7. Tests (toy cohort only)

Python tests that start the real engine are skipped when `Rscript` is missing. The image build runs all of them.

- **Contract**: canonical errors for each malformed spec (unknown field, unknown variable, x without the
  exposure role, a covariate set not listed for y, an unknown population or modifier), with no data access.
  `spec_id` is stable and independent of `family`.
- **Grid**: every exposure × outcome × (none + modifiers) runs. `not_applicable` rows match the rule.
  `support_counts` equals the counts of `run_spec` for each spec.
- **Planted effects** (as in the prototype's `tests/test_toy.R`): e4 on plaque density, anxiety on plaque
  density, e4 on the memory slope, and e4 on incident dementia, each within tolerance.
- **Release**:
  - A population or modifier with a small cell is withheld with `cell below minimum`. n below 50 is withheld
    with `n below minimum`.
  - A registry whose level label contains a sample ID from the ID list is withheld with `ID-like content`.
  - Withheld rows have every estimate and count empty.
  - Digit runs outside hash columns and unexpected columns are refused.
- **Ledger**:
  - A duplicate spec counts once.
  - In an open family, the `fdr` reported for a row never decreases as specs are added.
  - A declared family refuses specs that were not declared.
  - The owner is the caller's project.
- **Cache**:
  - A hit is logged.
  - Withheld results are cached as withheld.
  - Changing data, rules or engine misses the cache.
- **No individual-level data at rest**: after a test session, scan `ledger.sqlite`, `cache.sqlite` and the logs
  for the toy IDs (`T0001`...) and for per-person values. The scan must find nothing.
- **Isolation**: one process per call; a request that sleeps past the timeout is killed and returns a reason
  category; the engine's stderr never reaches the response.
- **Cohort-agnostic**: whole-word grep for cohort words in `r/engine.R`, `r/cli.R`, `r/release.R` and the Python
  files. The list is the prototype's ROSMAP list plus `radc`, `rosmap`, `projid`.
- **Prototype equivalence** (outside the repository, like the airlock-stats equivalence check): on the toy cohort,
  every spec of the grid gives the same unrounded values and counts from the ported engine as from the prototype
  (the version read for this plan).

## 8. What stays out of the public repository

- Everything else from the prototype's project: results, sample data and summaries, literature tables, the atlas
  outputs, and any estimate computed on real or sample ROSMAP data. The prototype's project is not named in this
  repository.
- The `id_check` and `qc_pilot` outputs.
- **A cohort's own registry.** Decided 2026-11-26 to publish the cohort's registry with generic source file
  names; changed 2026-12-04: the repository ships only `config/registries/toy_v0.json`. A cohort's registry is
  the site's analysis plan and lives with its data (`Data/meta/registries/`, `QUESTIONS_REGISTRY` pointing there;
  docs/configuration.md), so editing or removing an example in the repository never changes a running site's plan.
  The release audit checks that no dated data file name is left.

## 9. Decisions (2026-11-26) and the remaining question

| # | Question | Decision |
|---|---|---|
| 1 | The cohort's registry | Not in the repository; kept with the site's data (section 8; changed 2026-12-04) |
| 2 | Minimum thresholds | Kept as in the prototype and fixed as floors (see below); an influence check is considered for v2 |
| 3 | Caller identity | Per-project token, mapped to the project server-side; delivered as an environment variable of the project's agent containers (not a file other projects can read; section 3) |
| 4 | Retention and export | Ledger kept forever; cache entries of an old data version kept 180 days; ledger export to the project (section 5) |
| 5 | R environment | Pinned rocker image with a dated package snapshot; an image rebuild invalidates the cache |
| 6 | Family ids | `<project>/<name>` |
| 7 | References | The prototype's project is not named in this repository |

**Minimum thresholds (decision 2).** The thresholds are a guard against one accident: an estimate made from a
handful of people (a binary exposure level, an X × S cell, events or non-events, or an ordinal level with very few
people), where the estimate is close to those people's values. They are not a privacy guarantee:
- they do not apply to a continuous exposure, where one extreme person can dominate a slope whatever n is;
- the numbers (10, 50, 5) are conventions, not derived from a risk model.

Users cannot change derivations or normalisation, because the grammar is closed and the registry author defines
every variable, so they cannot move a count across a threshold. The main defences stay the closed grammar, the
named populations and aggregate-only output.

v1:
- `QUESTIONS_MIN_CELL` = 10, `QUESTIONS_MIN_N` = 50 and `QUESTIONS_MIN_ORDINAL_LEVEL` = 5 are floors. A site may
  set higher values. A lower value makes the server refuse to start.
- The documentation describes them as an accident guard, with the limits above.

v2 (to consider): an influence check that withholds an estimate when removing one person changes it by more than
a set number of standard errors (DFBETA). It is scale-free and covers continuous exposures. It is cheap for `ols`,
`logistic` and `cox`, and costly for `lmm_slope`.

## 10. Acceptance checks

1. The toy grid reproduces the prototype engine: the same unrounded values and counts for every spec.
2. The planted effects are recovered. `support_counts` equals the run's counts.
3. Withheld results carry a reason category only. No number from the data appears in a withheld row.
4. The cache, the ledger and the logs contain no individual-level values (scan test).
5. BH and family rules: duplicates count once, open-family `fdr` never decreases, declared families are enforced,
   and the owner is a project.
6. Each call runs in its own process with a time limit, and engine stderr is never returned.
7. The engine and server contain no cohort words. airlock_core stays standard-library only.
8. airlock-stats is unchanged: its equivalence test passes with 0 looser.
9. The image builds. A smoke test over MCP on the toy cohort answers `describe_registry`, `describe_question`,
   `run_question` (cache miss, then hit), `declare_family` and `get_ledger`; `lab.sh questions ledger` writes the
   family's CSV and JSON into the project.
10. Release audit as for airlock-stats: no site values, no secrets, noreply author.

## 11. Rough effort

| Step | Content | Effort |
|---|---|---|
| 1 | airlock_core additions (`analysis_rules`, `check_rows`, `format_number`, `sanitize_text`, audit fields, caller) with tests (done) | 1 day |
| 2 | Engine port, `cli.R`, `release.R`, toy cohort fixtures, contract/grid/planted-effect tests, prototype equivalence (done) | 1–1.5 days |
| 3 | Server tools, ledger, cache, release path, ledger export, their tests (done; rate limit not implemented, off by default anyway) | 2 days |
| 4 | Container, `lab.sh questions`, project tokens, smoke test (done on rootless Podman 5.5 / arm64; to be repeated on the deployment host) | 1 day |
| 5 | Docs, demo cohort hookup, audit | 0.5 day |

About 5.5–6.5 days, in 4–5 reviewable commits. All questions are decided; steps can start in order.
