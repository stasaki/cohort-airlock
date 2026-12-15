# Omics fixtures

Synthetic datasets written by `stOmics::save_omics_rds()` using stOmics 0.1.0 with
`make_fixtures.R` (`TZ=UTC Rscript make_fixtures.R`; random values from a fixed seed). IDs are from
`tests/data/dummy_sample_ids.txt`. The sidecar format is described in docs/omics-sidecar.md.

| Dataset | What it covers |
|---|---|
| `dummy_expr` | RangedSummarizedExperiment, 30 features × 12 samples from 10 individuals (one with three samples), one missing value, scalar and non-scalar metadata, a metadata value containing an ID |
| `plain_se` | SummarizedExperiment without ranges, assay `counts`, no `individual_id` (`n_individuals` is null), no metadata (`metadata.fields` and `metadata.other` are `{}`), failed strict check |
| `all_missing` | every assay value missing (`values` has only `missing_rate`; NA in the QC tables); numeric and logical scalars, a missing scalar and a vector in metadata |

git does not keep modification times, so tests copy these files and set each `.rds` time to its sidecar's
`source.mtime` first.
