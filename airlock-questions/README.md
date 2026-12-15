# airlock-questions

This MCP server runs pre-specified association analyses on one cohort and returns checked
aggregates. The site registry defines the available models. The engine accepts only
`method = "default"`. The [Method SDK](../method-sdk/README.md) is a separate environment
for developing and reviewing draft methods on synthetic data.

## Implementation

| File | What |
|---|---|
| `server.py` | The MCP server: `describe_registry`, `describe_variable` and `describe_panel` (counts and distributions of one variable, feature or panel in a named population; small counts as `<min_cell`, no minimum or maximum, ages top-coded), `describe_question`, `run_question`, `run_scan` (every feature of a panel), `declare_family`, `run_family` (a declared family in one call), `get_ledger` (filters `fdr_below`, `top`, `columns`); the caller's project from its bearer token; every answer through `run_checked` (final ID check, audit log with caller, spec_id, family, released) |
| `questions/service.py` | The tools and the release path: format, `check_rows` (with the engine's key scan), withheld rows keep only which question and why |
| `questions/ledger.py` | Families (open or declared, owned by a project, `<project>/<name>`), entries, BH (running maximum in open families, placeholders in declared ones), SQLite |
| `questions/cache.py` | Released results by spec, data, engine and rules hash (SQLite); old data versions pruned after `QUESTIONS_CACHE_DAYS` |
| `questions/registry.py` | The registry, where its source files are (`QUESTIONS_SOURCE_DIR`, `QUESTIONS_SOURCE_FILES`), their SHA-256 |
| `r/engine.R` | The engine: registry loading and validation, data preparation, canonical questions and `spec_id`, support counts, model fits (ols, ordinal logistic, logistic, LMM slope, Cox), panels (wide person-level files such as an omics panel: a feature as x or y, or every feature in a scan). Cohort-agnostic. |
| `r/release.R` | The engine's own scan of the rows against the source keys (hit counts only), text helpers |
| `r/cli.R` | One request per process: JSON on stdin, JSON on stdout (modes `info`, `canonical`, `support`, `run`); stderr only to the server log |
| `questions/engine.py` | Runs `cli.R` as a fresh process per request with a time limit; failures keep their category only |
| `registry/schema.json` | The registry grammar |
| `../config/registries/` | `toy_v0.json` (synthetic toy cohort, `tests/questions/toy`). A cohort's own registry is kept with the site's data, not here (docs/configuration.md) |

Settings: `QUESTIONS_REGISTRY` (required), `QUESTIONS_SOURCE_DIR`, `QUESTIONS_SOURCE_FILES`, `QUESTIONS_STATE_DIR`,
`QUESTIONS_TOKENS_FILE`, `QUESTIONS_TIMEOUT`, `QUESTIONS_SCAN_TIMEOUT`, `QUESTIONS_CACHE_DAYS`, and the airlock_core settings (`PRIVACY_PROFILE`,
`SAMPLE_ID_FILE`, `ID_COLUMNS`, `QUESTIONS_MIN_*`; docs/configuration.md). The data folder must be read-only.

R 4.x with `jsonlite`, `openssl`, `survival`, `MASS`, `lme4`; Python with `requirements.txt`. Tests:
`tests/test_questions_engine.py`, `tests/test_questions_service.py`, `tests/test_questions_panels.py` (skipped without
R).

Panels and scans (plan: [docs/autonomous-analysis-plan.md](../docs/autonomous-analysis-plan.md)): a registry's
`panels` names wide person-level files (`.rds`, `.csv`, `.tsv`, optionally gzipped), their key column, a pattern for
the feature columns, and the model when a feature is the outcome. A question names one feature as
`"<panel>:<feature>"` (x or y); `run_scan` takes `"<panel>:*"`, fits every feature in one engine call, counts each
as a test of the family and releases or withholds each feature on its own. A panel whose column names include a
sample ID (a transposed file) is refused.

Container: `Dockerfile` (rocker/r-ver 4.4.2 with its dated package snapshot, Python venv). With lab.sh:
`lab.sh questions build|up|down|restart|status|logs`, `lab.sh questions enable|disable <project>` (the project's
token, passed only to its agent containers), `lab.sh questions ledger <project> [FAMILY...]` (`export_ledger.py`).
Settings: [docs/configuration.md](../docs/configuration.md).
