# runner: deployment with rootless Podman (`lab.sh`)

Use Python 3.11+ on the host and rootless Podman. Keep the repository and site settings under
operator control, outside agent-writable directories.

Settings come from `config/site.env` (copy `config/site.env.example`; see [docs/configuration.md](../docs/configuration.md)).
The [Method SDK](../method-sdk/README.md) works independently. Run `runner/lab.sh method new spearman`,
then `runner/lab.sh method dev spearman` and `runner/lab.sh method test spearman` from the same directory.

## Project modes

Run these commands on the host. The mode applies to the whole project and persists across launches.

```sh
runner/lab.sh new screen                      # autonomous by default
runner/lab.sh questions enable screen         # separate questions token, after setup
runner/lab.sh mode screen                     # print current mode
runner/lab.sh mode screen --interactive       # after closing this project's sessions
runner/lab.sh mode screen --autonomous        # revoke stats and disable custom runs
runner/lab.sh mode screen --history           # JSON lines, UTC time, host UID/user, old/new mode
runner/lab.sh new custom --interactive        # opt in at creation
```

- **Autonomous** mounts only the project's own folder, public Resource and its own agent HOME.
  It can access the questions network and the internet. Configure the registry and start
  `lab.sh questions up` to use questions with Claude Code or Codex. Without a questions token
  there is no fallback to stats. Antigravity lacks questions header expansion.
- **Interactive** also joins the stats network and grants a project-specific stats token.
  Only Interactive permits `run` (including `--raw`), `export` and project RStudio with `--data`.
  Only a host operator can start a real-data runner. The questions token stays independently managed.
- A project lock covers agent and runner sessions. Stop the project's agents, runs and project RStudio
  before switching. The host keeps the policy and history in `$LAB_STATE_DIR/modes/<project>.jsonl`.
  Protect and back up the state directory. The log identifies the host account, not individuals using a shared account.
- Switching preserves project files, including existing exports and custom instructions. Review these files and
  the Containerfile before increasing access. Use a fresh project when earlier outputs must stay out of view.
  Each project and mode has a separate login. A mode change may require signing in again.

### Upgrading an existing lab

Stop old agents and runners before upgrading. Projects without a mode record default to Autonomous.
Choose a separate `QUESTIONS_NET` and subnet. Remove old `QUESTIONS_IP` overrides or move them into that subnet.
Run `lab.sh setup`, then `lab.sh questions restart` if configured and `lab.sh stats restart` if using stats.
The launcher rejects stats images and containers without both project authentication and the numeric
support check. A checkout alone cannot update a running container. For projects that need the former workflow,
run `lab.sh mode <project> --interactive`. Existing questions tokens can be reused.
The old shared HOME stays on the host. Review customized project instructions after switching.

## Folders

Three top-level folders, none inside another:

| Folder | Contents | Agent | Runner | airlock-stats |
|---|---|---|---|---|
| `Projects/` | code, dummy data, results that came through the export | own project read-write, other projects read-only in Interactive | own project, read-only | no |
| `Resource/` | data anyone can download without an application | read-only | read-only | read-only |
| `Data/` | individual-level data | not mounted | read-only (`projects/<project>` writable) | read-only |

```
Projects/project1/        src/ sample/ (dummy data) results/ (exported) Containerfile .mcp.json AGENTS.md CLAUDE.md
Projects/transcriptome1/  src/ ...                  preprocessing code for a dataset is a project too
Data/Transcriptome/Transcriptome1/  raw/ processed/ (QC, normalized)
Data/projects/project1/   data/ (project-specific inputs) processed/ summary/ (read_summary) logs/ (runner)
Data/meta/                sample_ids.txt, docs.txt (read_doc allowlist), pseudo_ids/
```

Code and data are in separate trees; use the same project name in both. Code never names real-data paths: it reads
the project's data folder from `PROJECT_DATA`, which `lab.sh run` sets to `/data/projects/<project>`, and falls back
to `sample/` when it is not set (in the agent containers). `sample/` has the same `data/ processed/ summary/` folders
with made-up values, so the same script runs on dummy data and on real data unchanged:

```r
root <- Sys.getenv("PROJECT_DATA", "sample")
ids  <- readLines(file.path(root, "data", "ids.txt"))
write.csv(counts, file.path(root, "summary", "counts.csv"))
```

Every individual-level file is under `Data/`, so "Data is never mounted in an agent" covers all of it. Projects can
have deeper folders (`Projects/analysis/project1`) if needed, but keep no symlinks into `Data/`: harmless in
containers, where the target is not mounted, but followed by an agent running directly on the host.

- **Resource** is for reference genomes, GENCODE, dbSNP, gnomAD frequencies, GTEx public aggregates, and things
  built from them (e.g. STAR indexes). Data that needs an application (dbGaP, EGA, UK Biobank, GTEx
  individual-level) goes in `Data/` even when it is called "public", and so does anything built from your own cohort
  (e.g. cohort allele frequencies). Runners cannot write to Resource, so cohort-derived files land in `Data/` anyway.
- Put versions in paths (`Resource/genome/GRCh38/gencode_v44/`) and a `SOURCE.toml` in each dataset folder
  (`runner/SOURCE.toml.example`: url, version, download date, `access = "open"`). `lab.sh claude` (codex, agy)
  refuses to start if any file in Resource is not under a folder whose `SOURCE.toml` says `access = "open"`, so a
  controlled-access file copied there by mistake is caught before an agent can see it. `lab.sh resources` lists the
  datasets for methods sections.
- Results reach `Projects/` only through the export; before that, the agent reads them with `read_summary`.
  `lab.sh export <project> [DIR...]` (`export.py`, in the airlock-stats image without network) copies files from
  `summary/` to `Projects/<project>/results/` with the same checks as `read_summary` (IDs, privacy rules),
  so Projects receives only what the agent could already read. Other files (Parquet, RDS, images, symlinks, failing
  files) are not copied and a line says why; nothing in `results/` is deleted.
- Steps that need the internet (an API such as AlphaGenome or STRING, a download) cannot run in the runner. The
  runner writes the query (a variant or gene list) to `summary/`, `lab.sh export` copies it to `results/`, the
  project's agent runs the query in its container and writes the answers to `fetched/` in the project, and later
  runner steps read them from `/code/fetched/`. API keys go to the agent with `--secret id=FILE` (at
  `/run/secrets/<id>`, for that project's agent only). Prefer a downloadable database in Resource when there is one.
- Resource is at `/resource` in the agents, the runners and airlock-stats, so the same code paths work in all of them.
- airlock-stats is shared and sees all of `Data/`: every Interactive project can get aggregates of any dataset. This
  assumes the same data use terms for all projects; run separate instances (`STATS_NAME`, `STATS_NET`, `DATA_DIR`)
  for data under different terms.

## Containers

| Container | Sees | Network |
|---|---|---|
| `airlock-stats` (one; `STATS_NAME`) | `Data` and `Resource` read-only, its call logs | internal network only (fixed IP), no internet |
| `airlock-questions` | Data read-only, ledger and cache | dedicated internal network |
| `lab-<project>-claude` / `-codex` / `-agy` | `Projects/<project>` read-write, Resource read-only, other projects only in Interactive unless `--own-only` | questions + internet, plus stats in Interactive |
| runner for `<project>` | `Data` and `Resource` read-only, `Data/projects/<project>` writable (its `data/` read-only), `Projects/<project>` read-only, `airlock_core/` read-only | none |
| `lab-rstudio` (people, one) | `Projects`, `Data`, `Resource` read-write (a file browser for the server) | internet; localhost port |
| `lab-<project>-rstudio` (people) | `Projects/<project>` read-write, `Resource` read-only; with `--data` the runner's data mounts | internet; localhost port |

## Interactive examples

```
cp config/site.env.example config/site.env   # set DATA_DIR, PROJECTS_DIR and RESOURCE_DIR
runner/lab.sh setup                          # internal network + airlock-stats image
runner/lab.sh stats up                       # start the shared airlock-stats (after lab.sh setup: stats restart)
runner/lab.sh new project1 --interactive     # Projects/project1/, Data/projects/project1/
runner/lab.sh link project1 Proteomics/Dataset1 Phenotype/catalogs   # inputs: data/<path> -> Data/<path> (relative links)
runner/lab.sh link paper1 projects/project1/processed/results   # another project's outputs as inputs
runner/lab.sh build project1                 # runner image from the project's Containerfile + agent image on top
runner/lab.sh update project1                # agent image only, without the cache: latest Claude Code, Codex, agy, gh
runner/lab.sh claude project1                # Claude Code for project1 (first run: log in; kept for this project and mode)
runner/lab.sh claude project1 --gpus 0       # the same with a GPU, for testing GPU code on the dummy data
runner/lab.sh claude project1 --gpus 0 --resume   # lab options first, then the tool's own (here Claude's --resume)
runner/lab.sh claude project1 --secret alphagenome=~/.config/lab/alphagenome_key   # an API key the agent can use
runner/lab.sh claude project1 --secret github=~/.config/lab/github_ro_token   # read-only GitHub: fetch, clone, gh (no push)
runner/lab.sh export project1 alphagenome    # summary/alphagenome -> Projects/project1/results/alphagenome (checked)
runner/lab.sh codex project1                 # or Codex, or: runner/lab.sh agy project1 (Antigravity CLI)
runner/lab.sh run project1 --gpus 0 -- Rscript src/run_qc.R
runner/lab.sh run transcriptome1 --write Transcriptome/Transcriptome1/processed -- Rscript src/normalize.R
runner/lab.sh resources                      # Resource datasets with version, date and URL; checks SOURCE.toml
runner/lab.sh inventory                      # file list with IDs masked (see airlock-stats/README.md)
runner/lab.sh classify <inventory dir>       # label the inventory's files (rules, then an optional local LLM)
runner/lab.sh status                         # containers and networks
```

### Update checks at launch

In a terminal, `lab.sh claude <project>`, `lab.sh codex <project>` and `lab.sh agy <project>`
check the selected tool before starting it. If a newer release is available, the prompt looks like this:

```
lab: Claude Code 2.1.100 → 2.1.110 available.
Update all configured agents and gh for project1 now? [y/N]
```

- Enter or `n` starts the installed version. A later launch can offer the same release again.
- `y` runs the equivalent of `lab.sh update <project>` before launch. This rebuilds the project's
  agent image for all configured tools and gh. It leaves the runner image and existing sessions alone.
  If the build fails, launch continues with the existing image.
- The host uses `curl` with a three-second timeout to read public release metadata from Claude's
  download service, GitHub's Codex releases API or Antigravity's Linux manifest. No project data or
  agent credentials are sent. The version probe runs without networking or project mounts.
  Results are cached for 24 hours under `$LAB_STATE_DIR/update-checks/`. Rebuilding the image
  invalidates the installed-version lookup.
- Failed checks and non-terminal launches skip the prompt. Set `LAB_CHECK_UPDATES=0` in the site
  settings to disable checks, or use `LAB_CHECK_UPDATES=0 lab.sh claude project1` for one launch.
  You can still run `lab.sh update <project>` manually.

### Agents

- The agent image (`runner/agent.Containerfile`: Claude Code, Codex, Antigravity CLI; choose with `LAB_AGENTS`) is
  built on top of the project's runner image, so agents test code on dummy data in the same environment.
- Agent HOME is `$LAB_STATE_DIR/agent-homes/<project>/<mode>` (0700). Only agents of the same
  project and mode share login settings and history.
- Codex and Antigravity read `AGENTS.md`; Claude Code reads `CLAUDE.md`. `lab.sh new` writes the rules (where the
  data is, `PROJECT_DATA`, data rules) into `AGENTS.md` from `runner/autonomous-AGENTS.md` or `runner/project-AGENTS.md`, and a `CLAUDE.md` that
  imports it (`@AGENTS.md`), so there is one copy. Switching replaces unmodified templates and preserves custom instructions.
- Several agents can run at once on one project, including two of the same tool (`lab-<p>-claude-2`, ...).
  They share the project folder and the HOME, so for cross-review:
  - start the reviewer with `--ro` (`lab.sh codex project1 --ro`): it sees the project read-only and cannot
    change files while another agent works on them;
  - or let one agent call another in its own container (all three are in the image), e.g. from Claude Code:
    `codex exec "Review the uncommitted changes (git diff) for statistical and coding errors"`, or from Codex:
    `claude -p "..."`. The called agent has the same access as the caller, nothing more.
  - Two agents editing the same files at once will overwrite each other; give writers separate files or
    branches (`git worktree add`).
- In Interactive mode, `lab.sh new` and every agent start configure the `stats` MCP server (`http://$STATS_NAME:8000/mcp`) into each
  agent's config in the HOME: Claude Code (pre-approval of the project's `.mcp.json`), Codex (`.codex/config.toml`),
  Antigravity (`.gemini/config/mcp_config.json`; check with `/mcp`, its config location has changed between versions).
- Any agent run outside these containers (e.g. from an RStudio terminal) sees whatever that container mounts.
  Use agents only through `lab.sh`.

### Runs

- `lab.sh run` saves the full output to `Data/projects/<project>/logs/` and shows it only if it contains nothing that
  looks like a sample ID (`airlock-stats/runner_output.py`, strict check including short IDs); otherwise it shows the
  exit status, the error types and the log path. `--raw` streams output unchecked (do not paste it to an agent).
  With short numeric sample IDs, any number equal to one withholds the output; that is deliberate.
  Each log starts with what produced the outputs: the project's git commit (and whether it had uncommitted
  changes), the runner image ID, writable folders, GPUs and the command.
- `--write DIR` makes one more folder in `Data/` writable, e.g. a dataset's `processed/` when a dataset project
  preprocesses it. `Data/` itself and `meta/` cannot be made writable.
- The runner has `airlock_core/` on its `PYTHONPATH` (read-only), so Python code can use pseudo-IDs:
  `from airlock_core.pseudo_ids import PseudoIdMap` (see airlock-stats/README.md).

### RStudio

RStudio is for people and never holds coding agents. `lab.sh rstudio build` builds the general image
(`runner/rstudio.Containerfile`: rocker/ml with gh, rclone, PLINK, tensorQTL); `lab.sh rstudio up|down` runs it
with Projects, Data and Resource read-write at `/root/Projects` etc., your `~/.ssh`, `~/.gitconfig` and rclone
config read-only, and all GPUs (`RSTUDIO_GPUS`). Its HOME is `RSTUDIO_DIR/home`; `RSTUDIO_DIR/etc/Rprofile.site`,
`etc/rsession.conf` and `site-library/` are mounted if present; `RSTUDIO_EXTRA_MOUNTS` adds more folders (e.g. old
project folders while migrating). It refuses to start if that HOME holds Claude, Codex or Antigravity settings,
since an agent there would sit next to all the data.

`lab.sh rstudio <project>` runs RStudio on the project's runner image (rebuilt automatically when the runner
changes; the runner must be rocker-based), with the project at `/projects/<project>` and dummy data only;
`--data` adds the runner's data mounts and `PROJECT_DATA`, so the same script runs on real data. Interactive work
leaves no provenance log: rerun final results with `lab.sh run`. Each RStudio listens on a localhost port
(general `RSTUDIO_PORT`, default 8012; projects from 8020 up) with the password in `$LAB_STATE_DIR/rstudio.env`;
log in as `root` (rocker's rootless mode: files are yours on the host). From your computer:
`ssh -L 8012:localhost:8012 <host>`.

## Podman notes

- Podman with the CNI network backend (common with Podman 4) has no DNS on internal networks: airlock-stats gets a
  fixed IP (`STATS_IP` on `STATS_NET_SUBNET`) and agent containers map its name (`STATS_NAME`) to it.
- Some rootless Podman setups route between bridges. An Autonomous container might still be able
  to open a TCP connection to the stats address. The server independently checks an Interactive bearer
  token on every tool call, including calls made without the generated client configuration.
- On a shared GPU host, use specific GPUs (`--gpus 0`) rather than all of them.
