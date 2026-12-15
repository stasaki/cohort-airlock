# Configuration

Nothing site-specific is in the code. A site is configured in four places:

| Where | What | Who edits it |
|---|---|---|
| `config/site.env` (copy of `config/site.env.example`; or `LAB_ENV=/path/file`) | folders, network, ports, disclosure-control settings, local LLM | the person who runs `lab.sh` |
| `Data/meta/sample_ids.txt` | every sample and participant ID, one per line | data managers |
| `Data/meta/docs.txt` | docs `read_doc` may return word for word | data managers, after reading each file |
| privacy rules: `airlock_core/privacy_rules.toml` + a profile | column rules | per data policy |

Files in `Data/meta/` are on the real-data side: agents never see them, and runners cannot write to `meta/`.

## Folders

| Setting | Meaning |
|---|---|
| `DATA_DIR` (required) | Individual-level data. Read-only in airlock-stats and the runners, never mounted in agents. |
| `PROJECTS_DIR` (required) | One folder per project: code, dummy data, exported aggregates. |
| `RESOURCE_DIR` (required) | Open data only; every dataset folder needs a `SOURCE.toml` with `access = "open"`. |
| `LAB_STATE_DIR` | Host mode history, tokens, per-project and per-mode homes, logs and inventories. Default `~/.local/share/lab`. Keep separate from Data, Projects and Resource. |
| `STATS_LOG_DIR` | The call log (`calls.jsonl`, with full results). Default `$LAB_STATE_DIR/airlock-stats-logs`. |

The three data folders must not be inside each other; `lab.sh` checks this before every start. Inside `DATA_DIR`,
`lab.sh` expects `meta/` (ID list, docs allowlist, pseudo-ID mappings) and creates `projects/<project>/{data,
processed,summary,logs}`; datasets can be laid out as you like (e.g. `Transcriptome/Dataset1/{raw,processed}`).

## Sample ID list

`Data/meta/sample_ids.txt` (in containers `/data/meta/sample_ids.txt`; `SAMPLE_ID_FILE` overrides it for every
component). One ID per line; blank lines and lines starting with `#` are ignored. Include every ID type that can
appear in files: participant IDs, specimen or sample IDs, sequencing library and array IDs. Matching ignores case
and separators (`GTX-0001` = `gtx_0001`); numeric IDs with leading zeros also match without them. Add new IDs
**before** their data arrives. The list is re-read when it changes; if it is missing or empty, every tool stops.

## Disclosure control

Set in `config/site.env`; `lab.sh` passes them to the server, the export, the runner log check, the inventory and
classify, so all apply the same rules.

| Setting | Default | Meaning |
|---|---|---|
| `ID_COLUMNS` | `sample_id,subject_id,participant_id,iid,fid,id` | Column names always treated as ID columns (values never shown). Add your cohort's, e.g. `projid`. Columns whose values are in the ID list are treated as ID columns anyway. |
| `MIN_CELL` | `5` | Counts below this are shown as `<5` or merged into `(other)`. |
| `STATS_MIN_N` | `50` (minimum) | Minimum finite observations per distribution in `describe_file`. The higher of this and `MIN_CELL` applies. Add person keys to `ID_COLUMNS` for repeated measures. Invalid or lower settings prevent startup. |
| `MIN_ID_LEN_FOR_SUBSTRING` | `4` | IDs at least this long are also found inside other strings; shorter IDs only as whole values. |
| `PRIVACY_PROFILE` | **required** | Rule files added to the base rules, comma-separated container paths, or `none` for the base rules only (see below). |
| `TZ` | `UTC` | Time zone for times shown by `list_files` and `file_info`, and for the call log. |
| `MAX_FILE_MB`, `MAX_SUMMARY_MB`, `MAX_DOC_MB`, `MAX_CHECKSUM_GB`, `MAX_RETURN_CHARS` | 4000, 50, 5, 50, 50000 | Size limits. |
| `CRAM_REFERENCE` | (unset) | Reference FASTA (container path, e.g. under `/resource`) for decoding CRAM. |

### Privacy rules: base and profiles

`airlock_core/privacy_rules.toml` holds generic rules after HIPAA Safe Harbor, with common column names:

- `[age]`: numeric values above `max` (89) are refused in the listed columns (group them as `90+`); in what
  airlock-stats shows itself (`describe_file`, `value_counts`), a mean or quantile of these columns above 89 is
  shown as `90+` and a value above 89 is never shown as a category;
- `[year_only]`: only a 4-digit year is allowed in the listed date columns;
- `[forbidden]`: columns that must never appear (ZIP code, address, city, county, ...);
- `[row_level]`: tables that look like one row per person are refused (at least `min_rows` rows, at least
  `min_person_columns` columns about a person, no statistic column).

A **profile** adds your cohort's variable names. It has the same sections; lists are added to the base lists, and
a single value (`max`, `min_rows`, ...) replaces the base value. Profiles hold variable names only, never values.
Example: `config/profiles/radc-rosmap/privacy_rules.toml`. The image has the profiles in `config/profiles/` under
`/app/profiles/`; a site's own profile can live in `Data/meta/` (`PRIVACY_PROFILE=/data/meta/privacy_profile.toml`),
where people can edit it without a rebuild. Rules are re-read on every check. If any listed file is missing,
nothing is returned word for word.

`PRIVACY_PROFILE` is required: while it is unset, `lab.sh` starts no container of the airlock-stats image, and the
server and the export refuse to start. They also refuse to start when a listed rule file does not exist. Write `PRIVACY_PROFILE=none` to use the base rules alone. This way a site
whose rules depend on a profile cannot lose them by leaving the setting out (for example when copying an older
settings file). At startup the server logs the rule files, ID columns and minimum cell size it uses
(`lab.sh stats logs`).

`PRIVACY_RULES_FILE` replaces the base file itself; use it only if your policy differs from the base (for
example a different age limit for all columns), and keep a copy of the base's sections you still need.

### Analysis airlocks (airlock-questions)

Release thresholds of analysis results (`airlock_core.settings.analysis_rules()`). Each can only be made stricter:
a looser value stops the server.

| Setting | Default | Meaning |
|---|---|---|
| `QUESTIONS_MIN_CELL` | 10 (lowest allowed) | Fewest people in a binary exposure level, a modifier level, an exposure × modifier cell, events or non-events |
| `QUESTIONS_MIN_N` | 50 (lowest allowed) | Fewest people in a model |
| `QUESTIONS_MIN_ORDINAL_LEVEL` | 5 (lowest allowed) | Fewest people in a level of an ordinal outcome |
| `DIGIT_RUN` | 6 (highest allowed) | A result with this many digits in a row (outside hash columns) is withheld |
| `MESSAGE_LENGTH` | 160 (highest allowed) | Model messages are cut to this length (digits are shown as `#`) |

The count thresholds guard against an estimate made from a handful of people. They are not a privacy guarantee:
they do not cover continuous exposures, and the values are conventions. The main defences are the closed question
grammar, named populations and aggregate-only output (docs/airlock-questions-plan.md).

The server and where it finds the cohort:

| Setting | Default | Meaning |
|---|---|---|
| `QUESTIONS_REGISTRY` | (none; required to use it) | The cohort's registry, a container path, e.g. `/data/meta/registries/<name>.json` (see below). Shipped: `/app/registries/toy_v0.json`, the synthetic toy cohort |
| `QUESTIONS_SOURCE_DIR` | `/data` | Container path of the folder with the registry's source files |
| `QUESTIONS_SOURCE_FILES` | the registry's file names | `source=file,...` relative to `QUESTIONS_SOURCE_DIR`, e.g. a dated release file for the registry's `cross.rds`; panels too (`proteins=../../Proteomics/panel.csv.gz`; the file must be under `/data`) |
| `QUESTIONS_TIMEOUT` | 120 | Seconds per question (the engine process is stopped after it) |
| `QUESTIONS_SCAN_TIMEOUT` | 1800 | Seconds for a panel scan (`run_scan`) or a declared family (`run_family`) |
| `QUESTIONS_CACHE_DAYS` | 180 | How long cached results of an older data version are kept |
| `QUESTIONS_NAME`, `QUESTIONS_IP`, `QUESTIONS_IMAGE` | `airlock-questions`, `10.89.51.11`, `localhost/airlock-questions:latest` | Container, address on `QUESTIONS_NET`, image |
| `QUESTIONS_NET`, `QUESTIONS_NET_SUBNET` | `airlock-questions-net`, `10.89.51.0/24` | Dedicated internal network, distinct from the stats network |
| `QUESTIONS_STATE` | `$LAB_STATE_DIR/airlock-questions` | Ledger, cache, call logs and the projects' token hashes (real results; never visible to agents) |

The registry is the cohort's analysis plan: which variables exist, which roles they may take, and the model for
each outcome. `registry_hash`, which every result records, is its SHA-256, so it changes only when the plan does;
the data version is recorded separately (`data_hash`). Keep it this way:

- Put the registry with the data, e.g. `Data/meta/registries/<cohort>_v1.json`, and point `QUESTIONS_REGISTRY` at
  `/data/meta/registries/<cohort>_v1.json` (`/data` is already mounted read-only). It is edited on the host only;
  agents cannot see or change it.
- Name the source files generically in the registry (`cross.rds`) and map them to the site's files with
  `QUESTIONS_SOURCE_FILES`. A new data release then changes that setting, not the registry.
- A changed plan is a new file (`_v2`), not an edit of the old one: results keep pointing at the plan they used.
  After switching, run `lab.sh questions restart`.
- Project code that needs the same plan (on the real data, in the runner) reads the same file under `Data/`.

Each project that may use it needs `lab.sh questions enable <project>` once. That creates the project's token,
keeps it in `$LAB_STATE_DIR/questions-tokens/` (only on the host), and adds the `questions` server to the
project's `.mcp.json` with `Authorization: Bearer ${AIRLOCK_QUESTIONS_TOKEN}`. lab.sh passes the token only to that
project's agent containers, as an environment variable. The generated config uses token references.
Codex shell snapshots are disabled and its command environment excludes the active token variables.
Keep tokens out of project files and conversations.
airlock-questions is set up for Claude Code and Codex; Antigravity (agy) does not expand the token variable in its
MCP headers, so it has no questions server.

Agent containers start Claude Code with `ENABLE_CLAUDEAI_MCP_SERVERS=false`: the claude.ai connectors of the
logged-in account (Drive, Gmail, Docs, ...) are not loaded, since they would be a way out of the lab, and into
the user's mail, that bypasses the airlocks. `lab.sh questions disable <project>` revokes it; `lab.sh questions ledger <project>` writes the
project's families into `Projects/<project>/results/ledger/`.

## The docs allowlist

`Data/meta/docs.txt` (`DOCS_FILE` overrides it): one pattern per line, relative to `DATA_DIR`, then a label.
`*` matches within one folder level; `**`, `..` and absolute paths are ignored. See `config/docs.txt.example`.
List only files you have read: catalogs and codebooks with variable names and descriptions, not example values
or ranges.

## Containers and network

See [project modes](../runner/README.md#project-modes) before upgrading. Only Interactive projects
receive `AIRLOCK_STATS_TOKEN`. The host holds each token under `$LAB_STATE_DIR/stats-tokens/`.
The server reads the hashes under `$LAB_STATE_DIR/stats-access/` via a read-only mount.
Antigravity requires a literal header in the project's private Interactive HOME.
Returning to Autonomous revokes the credential, including cached copies.

| Setting | Default | Meaning |
|---|---|---|
| `STATS_NAME` | `airlock-stats` | Container name, and the host name agents use (`http://$STATS_NAME:8000/mcp`) |
| `STATS_IMAGE` | `localhost/airlock-stats:latest` | Image built by `lab.sh setup` |
| `STATS_NET` | `airlock-net` | Internal network (no internet) between Interactive agents and airlock-stats |
| `STATS_NET_SUBNET`, `STATS_IP` | `10.89.50.0/24`, `10.89.50.10` | Its subnet and the server's fixed address (change if they clash) |
| `LAB_AGENTS` | `claude codex agy` | Agents installed in agent images |
| `LAB_CHECK_UPDATES` | `1` | Check the selected agent for updates in a terminal. Set to `0` to disable [launch checks](../runner/README.md#update-checks-at-launch). |
| `GITHUB_TOKEN_FILE`, `LAB_BUILD_SECRETS` | (none) | Build secrets for project Containerfiles (never stored in images) |
| `RSTUDIO_DIR`, `RSTUDIO_PORT`, `RSTUDIO_EXTRA_PORTS`, `RSTUDIO_EXTRA_MOUNTS`, `RSTUDIO_GPUS`, `RSTUDIO_PROJECT_PORT` | see `site.env.example` | RStudio for people |

## Local LLM for `lab.sh classify` (optional)

`lab.sh classify` labels inventory rows with rules and, for the text files rules cannot decide, a local LLM. The
model reads file contents, so it must run on hardware covered by your data agreements, with an OpenAI-compatible
API (e.g. vLLM). It is called directly on the server's internal container network, never through a proxy.

| Setting | Meaning |
|---|---|
| `LOCAL_LLM_NETWORK` | The Podman network the LLM server is on |
| `LOCAL_LLM_URL` | Its chat completions URL on that network |
| `LOCAL_LLM_MODEL` | The served model name |
| `LOCAL_LLM_CONTAINER` | The server's container; its log is checked for a canary request before real data is sent |
| `LOCAL_LLM_KEY_FILE`, `LOCAL_LLM_KEY_NAME` | Optional env file with the API key, and the variable in it (default `VLLM_API_KEY`) |
| `LOCAL_LLM_WORKERS` | Parallel requests (default 4) |
