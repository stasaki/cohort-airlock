# Omics sidecar format (version 1)

An omics sidecar lets airlock-stats summarize an `.rds` dataset without loading its R object.
Any tool can write the version 1 metadata and tables described below. The Python reader
[`omics_sidecar.py`](../airlock-stats/formats/omics_sidecar.py) uses `format_version` for compatibility.
The `written_by` field records provenance only.

Use `describe_file` on the `.rds` path. The server detects `omics_sidecar` automatically.
Existing callers can still pass `{"format": "stomics"}` as an alias for `{"format": "omics_sidecar"}`.
Existing version 1 sidecars require no conversion.

The sidecar sits next to the real data and holds sample IDs, so it must stay on the real-data side like the
`.rds`. airlock-stats never shows its ID columns or values that match the sample ID list.

```
expr.rds
expr.stats/
  metadata.json
  colData.tsv.gz       one row per sample
  sample_qc.tsv.gz     one row per sample
  rowData.tsv.gz       one row per feature
  feature_qc.tsv.gz    one row per feature
```

A `.rds` is handled as an omics dataset when the folder `<name>.stats/` exists. Without `metadata.json`, or when the
`.rds` changed after the sidecar was written, the file is refused with a message to rewrite the sidecar.

Write the folder under a temporary name and rename it into place, so that readers never see a half-written sidecar.
Replacing a sidecar this way still leaves a moment with no folder; a read in that moment gets the same "rewrite the
sidecar" message and works again once the new folder is in place.

## metadata.json

"Optional" keys may be missing; "or null" keys may be `null`. Other keys are ignored.
`tests/test_omics_sidecar.py` checks every fixture against this table and the one under Tables.

| Key | Type | Meaning |
|---|---|---|
| `format_version` | integer | `1`. Any other value is refused. |
| `written_by` | string | Tool and version, e.g. `"Example Writer 2.0"` (shown) |
| `written_at` | string | ISO 8601 time, e.g. `"2026-11-26T20:26:00+0000"` (shown) |
| `source.file` | string | The `.rds` file name (not checked: a dataset may be renamed together with its sidecar folder) |
| `source.size` | integer | Its size in bytes when the sidecar was written |
| `source.mtime` | number | Its modification time (seconds since 1970) when the sidecar was written |
| `source.sha256` | string, optional, or null | SHA-256 of the `.rds` contents, 64 hexadecimal digits. Checked when present and not `null` (see below). |
| `class` | string | e.g. `"RangedSummarizedExperiment"` |
| `assays` | list of strings | Assay names |
| `assay_name` | string | The assay summarized in `values` |
| `n_features` | integer | Number of features (rows) |
| `n_samples` | integer | Number of samples (columns) |
| `n_individuals` | integer, optional, or null | Distinct individuals (`individual_id` in colData); `null` when colData has no `individual_id`. Enables "samples per individual". |
| `strict_check.passed` | boolean | The writer’s dataset validation result. Independent of airlock-stats disclosure checks. |
| `strict_check.gene_ids` | boolean, optional | When it passed: whether it passed with gene ID checks (`false`: only without them) |
| `strict_check.message` | string, optional | When it failed: why (shown, masked for IDs) |
| `metadata.fields` | object | Single-value metadata to show: name → string, number or boolean (`dataset_id`, `tissue`, `genome`, `data_type`, ...); `{}` when there is none. Values are masked for IDs. |
| `metadata.other` | object | Metadata that is not a single value (or is missing): name → short description such as `"data.frame (3 x 1)"`; `{}` when there is none. Only names and descriptions are shown. |
| `values.missing_rate` | number | Over all values of `assay_name`: the share missing |
| `values.mean`, `values.sd`, `values.p5`, `values.p25`, `values.p50`, `values.p75`, `values.p95` | number, optional, or null | Over the non-missing values of `assay_name`. Missing when every value is missing; `null` when not defined (e.g. `sd` of a single value, or `mean` with both `Inf` and `-Inf`). Recorded by the writer and withheld by the reader. |

The sidecar is current when `source.size` equals the `.rds` size and the `.rds` modification time is within
2 seconds of `source.mtime` (a newer or an older file is refused). Copy datasets with modification times kept
(`cp -p`, `rsync -t`).

Size and time cannot tell apart two files of the same size with the same modification time, e.g. another version
copied over the `.rds` with `cp -p`. When the sidecar records `source.sha256`, airlock-stats checks the contents
as well. Without a hash, it checks size and time only. The hash is
computed once per version of the file (path, inode, size, modification and change time) for as long as
airlock-stats runs, so a large `.rds` is read in full only after it changes. `null` means no hash was recorded; any
other value that is not 64 hexadecimal digits makes the sidecar count as out of date. `format_version` stays `1`:
the key is optional, and readers that do not know it ignore it.

## Tables

Tab-separated, gzip-compressed, with a header row; missing values empty or `NA`. The ID column comes first.

| File | Required columns | Other columns (examples) |
|---|---|---|
| `colData.tsv.gz` | `sample_id` | `individual_id` when the dataset has it (needed for "samples per individual"); the other sample annotations (batch, sex, age, ...; atomic columns only) |
| `sample_qc.tsv.gz` | `sample_id` | `n_nonmissing`, `missing_rate`, `mean`, `median`, `sum`, `n_above_zero` |
| `rowData.tsv.gz` | `feature_id` | feature annotations; for ranges, `seqnames`, `start`, `end`, `width`, `strand` and the range annotations (e.g. `symbol`) |
| `feature_qc.tsv.gz` | `feature_id` | `mean`, `sd`, `missing_rate`, `n_above_zero` |

`sample_id` and `individual_id` are always treated as ID columns: never shown, and dropped before `value_counts`.
Version 1 does not establish the contributing individuals for each precomputed statistic.
The reader withholds the `values` distribution and numeric summaries of the two QC tables.
Sample and feature annotations follow the [numeric distribution rules](../airlock-stats/README.md#numeric-distributions).
Category counts use `MIN_CELL`.

## Example writer

The optional stOmics R package is one example of a writer. The version 1 specification above is sufficient to implement another writer.
On the real-data side, `stOmics::save_omics_rds()` saves the object and its sidecar together.
For an existing file, run `stOmics::write_sidecar(readRDS(f), f)` where `f` is its path.
This writer reports the result of `check_SE(strict = TRUE)` in `strict_check`.

See [a complete synthetic sidecar](../tests/data/omics/dummy_expr.stats/) and
[the script that generated the fixtures](../tests/data/omics/make_fixtures.R).
Only regenerating those fixtures requires stOmics. The reader and tests use the files directly.
