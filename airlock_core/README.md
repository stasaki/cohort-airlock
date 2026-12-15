# airlock_core: disclosure control

Shared by every airlock server and tool, so all of them find IDs, suppress small cells, apply column rules and log
the same way. Standard library only (Python 3.11+), so host scripts and runner containers can import it without
installing anything: put the repository root on `PYTHONPATH` and `import airlock_core`.

| Name | Module | What |
|---|---|---|
| `IdGuard(path, min_len=4)` | `guard` | Loads the sample ID list (re-read when it changes). `ensure()`, `is_id(s)`, `contains_id(s)`, `mask(s)`, `text_has_id(text, strict=True)` |
| `PrivacyRules(path or [paths])` | `guard` | Column rules from the base file plus profiles. `check_text(text, suffix)` raises `UserError` naming the column, never the value |
| `UserError` | `guard` | An error whose message is safe to show to an agent |
| `safe_path(rel, base)` | `guard` | Resolves a path, refusing anything outside `base` (also through symlinks) |
| `norm(s)` | `guard` | Lowercase, letters and digits only: how IDs and column names are compared |
| `sig(x)`, `small(n, min_cell)` | `cells` | 4 significant digits; a count, or `<min_cell` when below the minimum cell size |
| `AuditLog(log_dir)` | `audit` | `write(tool, args, result, status, extra=None)`: one JSON line per call, with the full result (and extra fields such as caller or spec_id) |
| `run_checked(tool, args, fn, *, guard, audit, max_chars)` | `release` | Runs `fn()` and returns its text only if it passes: the ID list is readable, errors are safe, no long ID is in the text; truncates and logs |
| `PseudoIdMap`, `assign`, `read_id_list` | `pseudo_ids` | Pseudo-IDs for sample-level results; CLI `python -m airlock_core.pseudo_ids` |
| `settings` | `settings` | Environment settings: `sample_id_file()`, `privacy_rules_files()`, `min_cell()`, `id_columns()`, `min_id_len()`, `analysis_rules()` |
| `format_number(value, kind)`, `sanitize_text(text, max_length)` | `cells` | Analysis airlocks: `count` / `estimate` (`%.5e`) / `date`, as the R engine writes them; messages with digits as `#`, quotes removed, whitespace collapsed, truncated |
| `check_rows(rows, counts, *, columns, guard, rules, exempt, key_names, extra_hits)` | `release` | The release check of analysis rows: IDs in cells (exact, token, inside a value), ID column names, numbers in text, digit runs, count thresholds, column allowlist. Returns `Verdict(passed, reason, hits)`: one reason category for the caller, hit counts for the log only |
| `withheld_rows(rows, reason, value_columns)` | `release` | A withheld result: every value column empty, status `withheld`, the reason category |
| `ProjectTokens(file)` | `caller` | `project(authorization)`: the calling project from a bearer token; the file keeps token hashes only. CLI `python -m airlock_core.caller add|remove FILE PROJECT` |

A new airlock (a server that answers other kinds of questions) should build its answers as text and return them
through `run_checked`, use `small()` for every count it shows, and check any file it returns word for word with
`IdGuard.text_has_id(text, strict=True)` and `PrivacyRules.check_text`.

`privacy_rules.toml` is the base rule file; see [docs/configuration.md](../docs/configuration.md) for profiles.
