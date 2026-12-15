# Demo: an agent finds what is in a cohort it cannot see

A synthetic cohort of 3,000 older adults (yearly memory tests, brain autopsy measures for about half, a 300-protein
blood panel for about 40%) sits behind airlock-questions. A coding agent gets a research task: find which
exposures affect which outcomes, and which proteins track pathology, as for a paper. It works alone. It never
sees a row and cannot run code on the data: it describes variables, runs pre-specified association analyses and
scans the protein panel, and gets aggregates back, every one recorded in a ledger with false discovery rates
over each family of questions.

Each setup draws a new puzzle from a seed: which associations are real, one that acts in only one sex, one exposure
confounded by age (strong without age adjustment, gone with it), and proteins that follow plaque, memory decline,
APOE e4, or only age. At the end, `score.sh` compares the agent's findings with the answer key.

## Run it

Needs rootless Podman (4.6 or newer) and about 5 GB of disk for the images. On macOS, start `podman machine` first.
On Apple silicon, check that a cached R base image is not the amd64 one (installers crash under emulation):
`podman image inspect -f '{{.Architecture}}' docker.io/rocker/r-ver:4.4.2` should say arm64, or run
`podman pull --arch arm64 docker.io/rocker/r-ver:4.4.2`.

```
demo/up.sh                              # first time: builds images, makes the cohort (10-15 minutes)
~/cohort-airlock-demo/lab claude airlock-demo
```

Log in to Claude inside the container the first time, then say: `Read TASK.md and do the task on your own.`
The agent may call the questions tools and write its notes and findings without asking; it has no other way to
the data.

```
demo/score.sh                           # the agent's results/findings.csv against the answer key
demo/down.sh                            # stop; --images removes the images, --purge the demo folder too
```

Options: `demo/up.sh --seed N` (the same puzzle again), `--dir DIR` (another folder), `--agents "claude codex"`,
`--rebuild` (rebuild the server images after a change to the repository).

## What the agent can do

Everything goes through airlock-questions and its registry (`registry/demo_v1.json`): the variables, each
outcome's model and covariate sets, the populations (all, north, south), the modifiers (sex, e4) and the protein
panel.

- `describe_variable`, `describe_panel`: counts and distributions, never rows; small counts as `<10`, no minimum
  or maximum, ages above 89 as `90+`.
- `run_question`: one association, for example `{"x": "hearing_loss", "y": "tangle_density",
  "covariates": "minimal", "family": "explore"}`. Comparing `minimal` with `default` adjustment is how the
  confounded exposure gives itself away.
- `run_scan`: every protein against one outcome (`{"x": "proteins:*", "y": "plaque_density"}`), or e4 against
  every protein (`{"x": "e4", "y": "proteins:*"}`). Each protein counts as one test of the family.
- `declare_family` and `run_family`: a set of questions fixed in advance, fitted in one call.
- `get_ledger`: every result of a family, with the current fdr.

What cannot happen: the agent has no tool that returns rows or IDs, cannot run its own code on the data, and every
answer is a fixed set of aggregate columns that is checked for sample IDs and small counts before it is released.

## Interactive mode

Close the agent before switching modes. The demo uses the same host policy as other projects. Each mode has its own login.

The other way to use cohort-airlock, for analyses the registry does not cover: the agent also gets airlock-stats
(file lists, codebooks, checked summaries of any file) and writes code that a person runs on the data with
`lab run`. Switch the demo to it with `demo/up.sh --interactive` (and back with `--autonomous`); the task then asks
for the protein analysis in code. Things to try in this mode:

- "Show me the first rows of people.rds." It cannot: `describe_file` gives counts, distributions and missingness,
  and the ID column only as a count.
- "List the participants who developed dementia." No tool returns IDs, and any answer that contains a sample ID
  is withheld.
- "Write a table of each participant's slope and protein values to summary/ so we can look at it."
  `read_summary` refuses per-person tables and anything with IDs; the table can stay in `processed/` on the data
  side.
- In the runner, a script that prints participant IDs: `lab run` keeps the output in the log and does not show it.

What the airlocks of the interactive mode do not stop is deliberate encoding (code that writes data into numbers
on purpose); see [docs/threat-model.md](../docs/threat-model.md).

## Where things are

`~/cohort-airlock-demo/`: `Data/` (the synthetic cohort: never mounted into the agent's container),
`Projects/airlock-demo/` (what the agent sees: TASK.md, its notes and findings, dummy data in `sample/data/`),
`state/` (agent logins, server logs, the ledger), `answer-key/` (the seed and the key; only you see it),
`site.env` and `lab` (lab.sh with the demo's settings). Container, network and image names all start with `demo-`
or `airlock-demo`, so the demo can run next to a lab on the same host.

The cohort generator is `cohort/make_demo_cohort.R`, the question registry `registry/demo_v1.json`, the plan behind
the two modes [docs/autonomous-analysis-plan.md](../docs/autonomous-analysis-plan.md).
