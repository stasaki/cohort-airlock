# cohort-airlock

Lets coding agents analyze individual-level cohort data without seeing it: only checked aggregates pass the
airlock. See README.md for the design and docs/threat-model.md for what it protects against.

## Layout
- airlock_core/: disclosure control shared by every airlock (ID guard, privacy rules, minimum cells, number format,
  final output check, audit log, pseudo-IDs). Standard library only.
- airlock-stats/: the MCP server that summarizes files (formats/ has one handler per file format).
- runner/: lab.sh and its container files (agents, runners, RStudio).
- config/: example site settings and cohort profiles. docs/: threat model, policy template, configuration.

## Rules
- airlock_core/ (all of it), airlock-stats/common.py and airlock-stats/server.py are the core of the safety design.
  If a change is needed, explain why and get permission first.
- Add new file formats by adding a file to airlock-stats/formats/ (see _template.py).
- Handlers return only aggregate values. Never return rows or sample IDs.
- Write tests in tests/ and use only the synthetic data in tests/data.
- After any change, all pytest tests must pass (python -m pytest from the repository root).
- The threat model is accidental leakage, and sample IDs are the hard line (docs/threat-model.md). Judge design
  changes against it.
- Sample-level outputs use pseudo-IDs from airlock_core/pseudo_ids.py. Mapping files stay on the real-data side, and nothing
  pseudo_ids prints may contain a real ID.
- No site-specific values (host names, paths, cohort IDs, real file names) in the repository: they belong in
  config/site.env, Data/meta, or a profile under config/profiles with variable names only.
