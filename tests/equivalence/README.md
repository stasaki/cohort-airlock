# Equivalence of disclosure-control decisions

`harness.py` records what the disclosure-control code decides on a fixed set of inputs; `../test_equivalence.py`
checks the current code against `expected_decisions.json.gz` (6,545 decisions, all on synthetic data).

The recording was verified against the code this repository started from: the same inputs, run through both, with
the old single privacy rules file on one side and `airlock_core/privacy_rules.toml` plus the `radc-rosmap` profile
on the other. Of 6,897 decisions in that comparison (it also ran the older copy of the fixtures):

| Result | Decisions |
|---|---|
| identical | 6,599 |
| stricter (new code refuses or skips what the old code returned) | 148 |
| stricter (an age above 89 shown as `90+` or not shown, where the old code showed it) | 52 |
| same refusal, different reason given | 94 |
| same refusal, error message names the new command (`python -m airlock_core.pseudo_ids`) | 2 |
| same answer, formatting only (omics overview: messages on one line, `metadata: none`, `true`/`false`) | 2 |
| looser | **0** |

141 stricter decisions and every changed reason come from the three generic age column names added to the base
rules (`age_at_onset`, `age_at_diagnosis`, `age_baseline`): values above 89 in those columns are now refused, and
when a file breaks several rules the age rule is reported first. The other 7 come from the omics sidecar check:
an `.rds` more than 2 seconds older than its sidecar recorded, and a `source.sha256` that does not match or is
malformed, are now refused (for each of the two fixture copies); and in the current fixtures, whose sidecars carry
the `source.sha256` that stOmics writes, an `.rds` with other contents but the same size and modification time.
The 52 age decisions are `describe_file` (41) and `value_counts` (11) on `[age]` columns: a mean or quantile above
89 is shown as `90+`, and a category above 89 is no longer shown (counted in `(other)`); nothing is shown that the
old code hid. A control run of the new code without the
`radc-rosmap` profile gave 130 looser decisions, so the comparison does detect weakened rules.

The rename to `omics_sidecar` changed 32 recorded outputs. Of these, 30 changed only format labels,
validation labels or error guidance. Two report the size of `tests/data/omics/README.md`, which changed
when the spec link was renamed. All 6,545 cases retained their disclosure decisions and aggregate values.

The final edits to the omics fixture documentation changed six file size reports only.

The minimum support check for numeric distributions tightened 85 of the 6,545 recorded responses.
The changes replace distributions with withholding notices. No previously hidden statistic was released.
See also the threshold and repeated-measure cases in [test_numeric_support.py](../test_numeric_support.py).

The recording is the same on every platform: the harness writes its generated gzip files itself (stored blocks,
fixed header) instead of with zlib, and the export decisions hash the decompressed content of gzip files.

To record a deliberate change, see the docstring of `../test_equivalence.py`.
