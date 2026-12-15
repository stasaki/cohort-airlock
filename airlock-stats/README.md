# airlock-stats

An MCP server that returns only aggregate values from real data (`/data`). It never returns individual-level
records or sample IDs. Every tool's answer goes through `airlock_core.release.run_checked` (safe errors, the final ID
check, the audit log); see [docs/threat-model.md](../docs/threat-model.md).

Run it with `runner/lab.sh` (see [runner/README.md](../runner/README.md)), or build the image yourself from the
repository root: `podman build -t localhost/airlock-stats -f airlock-stats/Dockerfile .`

All MCP tools require an Interactive project bearer token. The lab mounts the token hash directory
read-only at `/stats-access` and manages client settings. See [project modes](../runner/README.md#project-modes).

## Tools

| Tool | Description |
|---|---|
| `list_formats` | Lists supported formats and their options |
| `list_files` | Like ls, with size, modification time and format. IDs in file names are replaced with `<ID>`, and names of the same shape are grouped (with the oldest – newest time); `sort="mtime"` lists the newest first |
| `file_info` | Any file or folder, whatever its format: exact size, mtime, ctime, symlink target; `same_as=` compares contents, `checksum=true` adds sha256 (see below) |
| `describe_file` | Auto-detects the format and summarizes the file (can be set explicitly with `options.format`). Tables show up to 200 columns; `options.columns` (e.g. `"tang,nft"`) picks columns by name |
| `value_counts` | Frequency table for one column (only for formats readable as tables; not allowed for ID columns) |
| `shape_counts` | How values are written, without the values: counts of value shapes per column, or per line of a text file (see below) |
| `read_summary` | Reads aggregate files in `projects/<project>/summary/` (.csv .tsv .txt .md .json, plain or gzipped) |
| `read_doc` | Reads docs you allowlisted in `Data/meta/docs.txt` (phenotype catalogs, READMEs); lists them, or searches them for a word |

### Two layers of defense

1. Each format's handler builds a summary with IDs masked and small counts suppressed.
2. `airlock_core.release.run_checked` inspects every tool's output and withholds it if anything looks like an ID (it is
   still logged).

If the sample ID list (`SAMPLE_ID_FILE`) cannot be read, all tools stop working. The server also refuses to start
if `DATA_ROOT` is writable, in case the `:ro` mount option is missing.

### File metadata (`list_files`, `file_info`)

To check that an input was regenerated, or that two files are the same, without reading them (`fileinfo.py`):

- `list_files` shows each file's modification time, and for a folder the newest time of the folder and anything
  inside it (at most 100,000 entries are read per call; past that the time is shown as `≥`, a lower bound).
  Symlinks are marked `link` and show their target's size and time; a broken link is marked `broken link`.
- `file_info(path)` gives the exact size in bytes, mtime and ctime. For a symlink it shows the target's path
  relative to `DATA_ROOT` and the target's size and times (projects' `data/` folders are mostly links, and the
  target's date is the one that matters); for a path through a linked folder, the real path.
  `same_as=<other path>` says whether two files have identical contents (sha256 of both, files up to
  `MAX_CHECKSUM_GB`), e.g. `normalized/x.rds` against `_identity_check/normalized/x.rds`. `checksum=true`
  prints the sha256 itself; a 64-character hash can by chance contain a string that the final ID check
  withholds (more likely with many short numeric IDs), so compare files with `same_as`.
- `describe_file` on a file it cannot read (an `.rds` without a sidecar that is not a data frame, an unsupported
  format) returns the error with the same file info.

Times are local time with the zone name (`TZ`, UTC unless the site sets it). Paths, including symlink targets,
are masked for IDs like names in `list_files`. All of this is file-level: sizes and times say nothing about
samples. A sha256 cannot leak an ID by accident; recovering the contents of a tiny file from its hash by guessing
is deliberate, which the threat model does not cover.

### Shapes (`shape_counts`)

`describe_file` gives types and distributions, but not how a file is written: mixed number formats (`0.01` next
to `<0.01` or `1e-05`), missing-value codes (`NA`, `.`, empty), the format of an ID column, a quoted delimiter
or a Windows line ending. `shape_counts` (`shapes.py`) shows that without values. A shape turns each run of
letters into `A` and each run of digits into `9` and keeps the other characters: `12.5` -> `9.9`,
`3e-05` -> `9e-9`, `chr1` -> `A9`, `S-ABC-XY123` -> `A-A-A9`. Runs are collapsed, so a shape does not show the
length of a value (`M` and `Female` are both `A`), and it has no letters or digits from the data except
missing-value and boolean words (`NA`, `NaN`, `NULL`, `TRUE`, ...) and the `e` of scientific notation.

Only counts of shapes are returned, and shapes in fewer than `MIN_CELL` rows are merged into `(other)`, as in
`value_counts`. ID columns are allowed (their shape shows the ID format); columns whose names are sample IDs are
pooled. `mode="columns"` (default) reads csv/tsv cells as written, not as parsed numbers, and works on every
format readable as a table. `mode="lines"` takes whole lines of a plain or gzipped text file, split at tabs or
commas, with `×N` for N identical fields in a row (`A9 | 9 | 9|9 ×1176` for a genotype row), for delimiters,
quoting, comment and header lines and ragged rows.

What it can still reveal: how many rows share a combination of shapes (at least `MIN_CELL`), and, in free text,
the number of words. That is aggregate structure, not values, and no sample IDs.

### Docs (`read_doc`)

Codebooks and dataset docs tell an agent which variables exist and what they mean, but `describe_file` only
summarizes them. `Data/meta/docs.txt` (see `config/docs.txt.example`) lists path patterns of files that
`read_doc` returns word for word, each with a label:

```
Phenotype/catalogs/*/*_catalog.csv   Phenotype variables: one catalog per .rds, describing its columns
```

`read_doc()` lists the groups and files, `read_doc(folder, search="tau")` returns matching lines from every doc
under the folder, and `list_files`/`describe_file` point from `x.rds` to `x_catalog.csv`. Only people edit the
list: runners cannot write to `meta/`. A listed file is still refused if it contains anything that looks like a
sample ID (strict check) or breaks the privacy rules. List only files you have looked at, with patterns that
cannot match other files.

## Formats

### Genetics

| Format | Files | What `describe_file` reports |
|---|---|---|
| `plink` | `.bed` + `.bim` + `.fam` (any one describes the set) | Samples (families, founders, sex, phenotype), variants by chromosome and type, duplicate/missing IDs, genotype call rate, allele frequency, MAF classes, sample call rate and heterozygosity |
| `plink2` | `.pgen` + `.pvar`/`.pvar.zst` + `.psam` | Same as PLINK 1; `{"part": "samples"}` summarizes every `.psam` column |
| `vcf` | `.vcf`, `.vcf.gz`, `.bcf` (index used if present) | Header (sample count only; INFO/FORMAT/FILTER names), records by chromosome, type, FILTER and QUAL, genotype summaries |
| `alignment` | `.bam`, `.cram`, `.sam` | Header (read groups counted, `SM`/`LB` never shown, `@PG` by name and version only), index totals for BAM, flags, MAPQ, read length, insert size, base quality |
| `fastq` | `.fastq`/`.fq`, optionally compressed | Read length, base quality, Q30, GC and N content (read names never shown) |
| `table` | `.bed` intervals | Headerless BED gets standard column names and a `length` column; `#chr` headers (tensorQTL) still work |

Large files are sampled, not read whole, and the output says how: PLINK reads evenly spaced variants
(`max_variants`, default 20,000); VCF and BAM take records from the start of each contig when indexed, otherwise from the
start of the file (`max_records`, `max_reads`); FASTQ reads from the start (`max_reads`). `{"full": "true"}` counts every
VCF record or FASTQ read. `MAX_FILE_MB` applies only to files that are loaded whole (tables, `.bim`, `.fam`, `.pvar`, `.psam`).

`value_counts` works on `.fam`/`.psam` (FID/IID/PAT/MAT/SID removed) and, with `{"part": "variants"}`, on `.bim`/`.pvar`.

CRAM: set `CRAM_REFERENCE` to the reference FASTA on the real-data side. Without it, CRAM is decoded without sequence
and base qualities (read length comes from CIGAR), and htslib does not try to download the reference.

Test fixtures are synthetic and can be regenerated with `python tests/data/genetics/make_fixtures.py`.

### Tables and R data

- **Text tables** (`.csv`, `.tsv`, `.txt`, optionally gzipped), **Parquet** and **R data frames** are summarized per
  column: ID columns hidden, no min/max, categories below `MIN_CELL` merged.
- **`.rds` data frames** (phenotype tables and the like) without a sidecar folder are read with `pyreadr` (data
  frames, matrices, vectors), or with `rdata` when `pyreadr` cannot (e.g. list columns; dates then appear as days
  since 1970). Row names are dropped and list columns are only named. `value_counts` works. R lists and S4 objects
  are refused. Fixtures: `tests/data/pheno/make_fixtures.R`.
- **Omics datasets** (`omics_sidecar`). Any tool can write the [version 1 sidecar](../docs/omics-sidecar.md)
  next to an `.rds` file (`expr.rds` → `expr.stats/`). airlock-stats reads the metadata and four summary tables
  without loading the R object. `describe_file` gives dimensions, number of
  individuals, the writer’s validation result, metadata fields (masked for IDs), and how many
  samples each individual has; `options {"part": "samples" | "sample_qc" | "features" | "feature_qc"}` summarizes
  one table, and `value_counts` reads the same tables with `sample_id` and `individual_id` dropped. If the `.rds`
  size or modification time (newer or older by more than 2 seconds) differs from what the sidecar recorded, or its
  contents differ from the optional `source.sha256`, the file is refused (copying without keeping modification
  times, e.g. `cp` without `-p`, also makes sidecars look stale).

### Adding a format

1. Copy `formats/_template.py` to a new file such as `formats/myformat.py`
2. Write `match` (decides which files it handles) and `describe` (the summary)
3. Restart the server (the file is loaded automatically)

If the format can be read as a table, also pass `load_table` to enable `value_counts`.
Tabular formats can reuse `common.describe_dataframe`.

## Column rules

Files leaving the real-data side (`read_summary`, `read_doc`, `lab.sh export`) are checked against per-column
rules (`airlock_core.PrivacyRules`): ages above 89 must be grouped (e.g. `90+`, per HIPAA Safe Harbor), dates must be
reduced to the year, and detailed geography such as ZIP codes must not appear. A file that breaks a rule is refused
with the column named (never the value); fix the script that writes the file rather than editing the output.

The rules are the base file `airlock_core/privacy_rules.toml` (generic names) plus your cohort profile with your own
variable names (`PRIVACY_PROFILE`, required: a profile path, or `none` for the base rules only; see
[docs/configuration.md](../docs/configuration.md)). Only exact column names (ignoring case and separators) are
matched, so aggregates such as `mean_age` are not affected.

The `[age]` columns are also top-coded in what airlock-stats itself shows: in `describe_file` (every table format,
the `.rds` handler, the omics sidecar tables, PLINK 2 `.psam`), a mean or quantile above 89 is shown as `90+`, and
an age above 89 is never shown as a top value; `value_counts` counts ages above 89 in the `(other)` row. With few
people, a 95th percentile or a mean above 89 is close to one person's age. Ages above 89 are not merged into a
shown `90+` count either, so nothing is shown that was hidden before. (`airlock_core.cells.sig_age` and
`above_age`, so every airlock shows ages the same way.)

Tables that look like one row per person are also refused (`[row_level]`): at least 10 rows, at least two columns
about a person (age, sex, APOE, education, diagnosis, dates, ...) and no column named like a statistic
(`n`, `mean_…`, `beta`, `p.value`, `logFC`, ...). This catches the common accident of writing a phenotype subset
with the ID column dropped. Write such tables to `processed/`; if a real aggregate is refused, name its statistic
columns. It is a heuristic: a per-person table with only one such column, or with a column named like a statistic,
still passes. Phenotype names are not in the list, since correlation tables between phenotypes would look per-person.

### Numeric distributions

For `describe_file` the server checks each distribution before computing the mean, SD and percentiles.
The minimum is the larger of `STATS_MIN_N` (default and floor 50) and `MIN_CELL`. A client cannot change
it. Missing values, infinities and failed numeric conversions do not count.

- A column needs enough finite observations. Each recognized ID column must also have enough distinct
  IDs on those rows, with no missing IDs. Selecting columns does not remove this check. Set `ID_COLUMNS`
  to include person identifiers. Without a person key, counts of observations or samples cannot establish
  how many people contributed.
- A pooled matrix needs enough distinct, exactly recognized sample columns with finite measurements.
  Genotype summaries require unique sample identifiers, enough variants and sufficient calls per variant.
  Technical quality summaries count reads or records, not people.
- Version 1 omics sidecars lack per-statistic contributor information. The server withholds the stored
  assay distribution and numeric QC distributions. Sample and feature annotations use the table rules.

A withheld distribution leaves structural metadata available, including row counts, missing rates
and distinct counts. Category counts still use `MIN_CELL`. The numeric threshold does not apply to
verbatim files such as `read_summary` or `read_doc`. Review those separately.

## Pseudo-IDs (`airlock_core/pseudo_ids.py`)

Sample-level results that an agent needs to judge (QC metrics, genotype/expression PCs, PEER factors, kinship
pairs, RNA–DNA genotype concordance) are written with pseudo-IDs such as `P4821` instead of real IDs.
The agent writes its decisions (e.g. `exclude.txt`) with pseudo-IDs, and the runner maps them back to real IDs.
The agent never sees a real ID.

1. On the host, create the project's mapping, from the repository root. Use host paths (adjust `../Data` to where
   your data lives); `/data` exists only inside containers. The command prints counts only, never IDs.
   ```
   python -m airlock_core.pseudo_ids assign ../Data/meta/pseudo_ids/project1.tsv ../Data/meta/project1_ids.txt \
     --sample-id-file ../Data/meta/sample_ids.txt
   ```
   `project1_ids.txt` lists the project's real sample IDs, one per line (e.g. the expression matrix's
   sample columns, or `bcftools query -l`). It contains real IDs, so keep it on the real-data side too.
2. Runner code converts IDs before writing to `summary/` (`lab.sh run` puts `airlock_core` on `PYTHONPATH`):
   `from airlock_core.pseudo_ids import PseudoIdMap`, then
   `qc["sample"] = PseudoIdMap.load("/data/meta/pseudo_ids/project1.tsv").to_pseudo(qc["sample"])`.
3. Runner code maps the agent's decisions back: `PseudoIdMap.load(path).to_real(read_id_list("exclude.txt"))`,
   or on the host: `python -m airlock_core.pseudo_ids to-real MAPPING exclude.txt OUT_FILE` (write `OUT_FILE` on the
   real-data side).

**Adding samples later:** add the new IDs to `sample_ids.txt` first, update `project1_ids.txt`
(the full list or only the new IDs both work), and rerun the same `assign` command. Existing pseudo-IDs never change,
so earlier `exclude.txt` files stay valid; new samples get random unused numbers with the same prefix and width,
so pseudo-IDs do not reveal which samples were added later.
The width is fixed when the mapping is created (default: room for 10× the first batch, at least 4 digits ≈ 10,000 IDs).
If a project may grow far beyond that, pass `--width 5` (≈ 100,000) or `--width 6` when creating it.

Rules built in:

- Numbers are random within a sparse range (at least 10× the sample count), so they reveal neither the order
  of the real IDs nor when a sample was added.
- A mapping is fixed per project. Rerunning `assign` keeps existing pseudo-IDs and only adds new samples.
  Use a separate mapping per project so pseudo-IDs cannot be linked across projects.
- Only IDs in the sample ID list get a pseudo-ID, so `read_summary` can still catch a real ID that leaks.
  Pseudo-IDs that the ID guard would mistake for a real ID are skipped.
- The mapping file is written with owner-only permissions and must stay on the real-data side
  (e.g. `Data/meta/pseudo_ids/`). Never copy it to `Projects/`.
- Errors and CLI output never contain real IDs, so they are safe to paste to an agent.

Random codes not derived from the real IDs fit HIPAA's re-identification code rule, as long as the mapping is not
disclosed.

## Inventory (`inventory.py`, `lab.sh inventory`)

Lists folders so an agent can help restructure them (e.g. moving real data out of old project folders) or audit
`Projects/` for real data, without seeing the data. It runs in the airlock-stats image without network and writes
to `$LAB_STATE_DIR/inventory/<time>/`:

- `inventory.tsv`: give this to the agent. Sample IDs in paths are `<ID>`; for each file it has the format, size,
  date, whether the name has an ID, and counts of distinct ID-like tokens in the first 2 MB (`ids_long`: strong
  signal; `ids_short`: short IDs, ordinary numbers can match). Binary files (BAM, RDS, Parquet, ...) are
  recognized from their first 8 KB and not read further.
  Folders with many files get one summary row. Symlinks are listed, not followed.
  Package and cache folders (`node_modules`, `__pycache__`, `.venv`, `site-packages`, `catboost_info`, conda
  environments, ...) are not walked: each gets one row for its whole tree, with a few files read.
  `--skip NAME` adds a folder name, `--no-skip` walks everything. Progress is printed every 10 seconds.
  For each git repository, it summarizes the whole history: files since deleted, files containing IDs, and
  top-level folders ever committed. Deleting real data from a project does not remove it from `.git`.
- `inventory_full.tsv` (mode 0600): the same rows with real paths. A plan made from the masked list refers to rows
  by `key`, and a script on the real-data side maps keys back to paths.

Hard-coded sample IDs in scripts (e.g. exclusion lists) show up as `ids_long` on code files; move them to a file in
`Data/` or use pseudo-IDs before the code goes to `Projects/`.

`lab.sh classify <inventory dir>` (`classify.py`) adds a `label` column: rules first (code, figure, document;
`individual` when the content or file names have IDs), then, optionally, a local LLM for the remaining text files
(`aggregate`, `individual`, `reference`, or `unsure`, which means treat as individual-level). Binary files are left
unlabelled. The model reads the files, so it must run on your own hardware, and it is called on the real-data side:
a container on the LLM server's internal network (`LOCAL_LLM_NETWORK`) calls its OpenAI-compatible endpoint
directly and has no other network. Before any real data is sent, a harmless request is sent and the server's log
(`LOCAL_LLM_CONTAINER`) is checked for it; if the server logs request text, nothing else is sent. Only labels from
the fixed list reach `inventory.tsv`; the model's short reasons, which may quote data, go only to
`inventory_full.tsv`.

## Environment variables

Set them in `config/site.env`; `lab.sh` passes them to every container of this image. Details in
[docs/configuration.md](../docs/configuration.md).

| Variable | Default | Description |
|---|---|---|
| `DATA_ROOT` | `/data` | Location of the real data |
| `SAMPLE_ID_FILE` | `$DATA_ROOT/meta/sample_ids.txt` | List of sample IDs (one per line); used by every component |
| `ID_COLUMNS` | `sample_id,subject_id,participant_id,iid,fid,id` | Column names treated as ID columns |
| `MIN_CELL` | `5` | Frequencies below this are suppressed |
| `STATS_MIN_N` | `50` | Minimum numeric support for `describe_file`. May only be raised. |
| `MIN_ID_LEN_FOR_SUBSTRING` | `4` | Minimum ID length for substring matching |
| `PRIVACY_RULES_FILE` | `airlock_core/privacy_rules.toml` | Base column rules |
| `PRIVACY_PROFILE` | **required** | Extra rule files on top of the base, comma-separated (e.g. `/app/profiles/radc-rosmap/privacy_rules.toml`), or `none` for the base only; nothing starts while it is unset |
| `MAX_FILE_MB` | `4000` | Maximum size of a file loaded whole (sampled formats such as VCF/BAM/FASTQ are exempt) |
| `MAX_DOC_MB` | `5` | Largest doc `read_doc` reads (uncompressed) |
| `MAX_SUMMARY_MB` | `50` | Largest summary file `read_summary` reads (uncompressed) |
| `MAX_CHECKSUM_GB` | `50` | Largest file `file_info` hashes (`checksum`, `same_as`) |
| `MAX_RETURN_CHARS` | `50000` | Longer answers are truncated |
| `CRAM_REFERENCE` | (unset) | Reference FASTA for decoding CRAM sequence and base qualities |
| `LOG_DIR` | `/logs` | Where the call log (`calls.jsonl`) is written |
| `ALLOWED_HOSTS` | `airlock-stats:8000` (image) | Host names that connections are accepted from; `lab.sh` sets it from `STATS_NAME` |
| `DOCS_FILE` | `$DATA_ROOT/meta/docs.txt` | Allowlist of docs for `read_doc` |
| `TZ` | `UTC` (image) | Time zone of the times shown by `list_files` and `file_info` (also of the call log) |
