# Data policy for coding agents (template)

Fill this in for your site and keep it next to your deployment. cohort-airlock's defaults assume the example
answers in *italics*; where yours differ, change the settings named in brackets and re-read
[threat-model.md](threat-model.md).

## 1. Data covered

- Datasets, cohorts and data types the agents may get aggregates of: …
- Data use agreements and IRB protocols that apply: …
- Do all projects on this deployment share the same use terms? *Yes.* (If not: one airlock-stats per set of
  terms, with its own `DATA_DIR`, `STATS_NAME` and `STATS_NET`.)

## 2. What may leave the real-data side

- Aggregate values (counts, means, model estimates, gene- or variant-level results): *may be published.*
- Individual-level data without identifiers: *may be published as supplementary material.* (If not: the
  per-person table check in `[row_level]` is only a heuristic; consider a person reviewing every export.)
- Sample and participant identifiers: *never.* Pseudo-IDs from `airlock_core/pseudo_ids.py`: *allowed; the mapping stays
  on the real-data side.*
- Minimum cell size: *5* [`MIN_CELL`].
- Ages: *above 89 grouped as 90+* [`[age]` in the privacy rules].
- Dates: *year only* [`[year_only]`].
- Geography: *nothing smaller than a state* [`[forbidden]`].
- Other variables that must never leave (e.g. free-text notes, rare diagnoses): … [add to `[forbidden]` in a profile].

## 3. Identifiers

- ID types in use (participant, specimen, sequencing library, array, ...) and where each list comes from: …
- Who updates `Data/meta/sample_ids.txt`, and when (it must include new samples before their data arrives): …
- Column names that always hold IDs: … [`ID_COLUMNS`].

## 4. Agents and services

- Coding agents allowed: … Model providers and their data retention terms: …
- Are agent conversations allowed to contain aggregates of this data? *Yes.*
- Online services that agents may query with exported aggregates (e.g. variant or gene lists): …
- Local LLMs allowed to read real data (`lab.sh classify`): … (must run on hardware covered by the agreements).

## 5. People and review

- Who may run `lab.sh` (and therefore read the data): …
- Who edits `Data/meta/docs.txt` and checks each allowlisted file: …
- Review of exported results before publication: …
- How often `Projects/` is audited with `lab.sh inventory`: …
- What to do when something leaks (who to tell, how to revoke keys, how to purge a repository's history): …
