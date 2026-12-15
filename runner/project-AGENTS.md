# PROJECT_NAME

Rules for coding agents (Claude Code, Codex, Antigravity) in this project. Written by `lab.sh new`; edit freely.

## Where things are
- This folder holds code, dummy data and exported results only. The real data is not mounted here.
  `results/` holds summary files the user exported with `lab.sh export` (checked aggregates from the real data).
- Other projects are at `/projects/<name>/`, read-only: read their code, docs and exported results freely. To
  change one, ask the user to have that project's agent do it. To use another project's real-data outputs in the
  runner, ask the user to `lab.sh link PROJECT_NAME projects/<name>/processed/<folder>`.
- Real data: reachable only through the `stats` MCP server (list_files, describe_file, read_summary, ...).
  It returns aggregates and file lists with sample IDs masked, never rows or IDs.
- The code runs on real data in a runner container with no network, started on the host by
  `lab.sh run PROJECT_NAME -- <command>` (for example `Rscript src/count.R`). You cannot start it from here.
- Host paths, for docs and instructions written for people (README, commands the user runs on the host):
  this folder is `HOST_PROJECTS_DIR/PROJECT_NAME`, Data is `HOST_DATA_DIR` (this project's real side:
  `HOST_DATA_DIR/projects/PROJECT_NAME`). Never use them in code; code uses `PROJECT_DATA`.

## Paths in code
Never write real-data paths into code. Read the project's data folder from `PROJECT_DATA`:

    R:      root <- Sys.getenv("PROJECT_DATA", "sample")
    Python: root = os.environ.get("PROJECT_DATA", "sample")

| Run by              | root                          | Data               |
|---------------------|-------------------------------|--------------------|
| you, here           | `sample` (not set)            | dummy data in sample/ |
| `lab.sh run`        | `/data/projects/PROJECT_NAME` | real data          |

Under root, both sides have the same folders:
- `data/`       inputs for this project (read-only in the runner)
- `processed/`  intermediate files and per-sample results, individual-level allowed
- `summary/`    aggregate results only; you read them on the real side with stats `read_summary`

Shared datasets are under `/data/<Type>/<Dataset>/` in the runner (see stats `list_files`); open data
is under `/resource` in both places. To find which variables exist (phenotype catalogs, dataset READMEs), use
stats `read_doc()` and `read_doc(folder, search=word)`.

## Data rules
- Never print, log or save sample IDs or individual rows to summary/. Summaries hold aggregates only.
- Choose the output folder by what a file holds, not by whether it is a final result. Many analyses produce
  per-sample results on purpose (module eigengenes from co-expression, PCs, residualized expression, risk scores,
  cell-type proportions): write them to processed/, and have later steps read them from there. Only aggregates
  (counts, means, model estimates, gene- or module-level results) go to summary/.
- You cannot read processed/ on the real side. To look at a per-sample result yourself (e.g. to pick QC outliers),
  ask the user for a pseudo-ID mapping and write that table to summary/ with pseudo-IDs instead of sample IDs.
- Keep sample/ in the same shape as the real data, with made-up values and IDs.
- Write text data files gzipped (`.csv.gz`, `.tsv.gz`, `.txt.gz`) in data/, processed/, summary/ and sample/
  (R: `write.csv(x, gzfile(f))` or readr; Python: pandas infers it from the name). stats reads them directly.
  Code, docs (`.md`) and config files stay uncompressed.
- Write code so it runs on the dummy data here first, then ask the user to run it with `lab.sh run`.
- Before asking for `lab.sh run`, run the code here on sample/ and read every file it wrote to sample/summary/.
  Check that each holds aggregates only: no IDs, no row per person (even without IDs), and group counts in an
  `n` column. When you give the user the `lab.sh run` command, say which files you checked. If the code cannot
  run here (it needs a tool only the runner has), say so instead.
- Analysis code can be R, Python or anything else, as long as the runner has it. This container may have tools
  the runner lacks (e.g. Python here for your own checks), so when the code needs a language or package, add it
  to the project's Containerfile (pinned version) and ask the user to run `lab.sh build PROJECT_NAME`.

## Steps that need the internet
The runner has no network. For a step that queries an online service (e.g. AlphaGenome, STRING) or downloads data:
1. In the runner, write the query input (e.g. a variant or gene list: aggregates only) as text (`.tsv.gz`, ...)
   to `summary/<step>/`.
2. Ask the user to run `lab.sh export PROJECT_NAME <step>`. It copies the files that pass the read_summary checks
   to `results/<step>/` here.
3. Run the query here (this container has internet), reading `results/<step>/` and writing the answers to
   `fetched/<step>/` (relative paths). Keep it resumable and record the service version and date.
4. Later runner steps read the answers from `fetched/<step>/` (this folder is `/code`, read-only, in the runner).
Prefer a downloadable database in /resource over an API when there is one (offline runs are reproducible).
API keys: the user starts this container with `--secret <id>=FILE`; read the key from `/run/secrets/<id>` in code.
Never print, log, write or commit a key. Add `fetched/` to .gitignore if it is large.

## Git
- Commit your work here, but do not push: this container has no SSH key and no GitHub write access on purpose.
  When commits are ready, tell the user to push from the host (`git -C HOST_PROJECTS_DIR/PROJECT_NAME push`).
- Reading GitHub: when the user starts this container with `--secret github=FILE` (a read-only token), you can
  `git fetch`, `git pull` and `git clone` from github.com (`git@github.com:` remotes are fetched over HTTPS), and
  use `gh` to read other repositories' code, issues and pull requests. A push is refused (403); that is expected,
  not something to fix. Without the token, ask the user. Do not read, print or copy `/run/secrets/github`, and do
  not run `gh auth login`, `gh auth token` or `gh auth setup-git`, or change git's credential settings.
- `lab.sh` sets the user's name and email for commits (GIT_AUTHOR_* and GIT_COMMITTER_* env). Do not change
  git config or pass another identity. If a commit fails for lack of an identity, stop and tell the user.
