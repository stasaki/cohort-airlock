# cohort-airlock

**AI agents ask research questions. Participant records stay at the study site.**

With cohort-airlock, a research team defines the variables, populations, and statistical models
available to an AI agent such as Claude Code or Codex. The agent chooses a question, the site runs
the analysis locally, and the agent uses the aggregate results to decide what to ask next.

<a href="https://stasaki.github.io/cohort-airlock/">
  <picture>
    <source media="(prefers-reduced-motion: reduce)" srcset="docs/assets/cohort-airlock-poster.jpg">
    <img src="docs/assets/cohort-airlock-loop.gif" width="960" alt="Open the 90-second concept film. AI asks cohorts around the world a research question. Each site keeps individual records local and returns checked summaries.">
  </picture>
</a>

**Global discovery. Local data.** · [Watch the 90-second film](https://stasaki.github.io/cohort-airlock/) · [Watch the 37-second short](https://stasaki.github.io/cohort-airlock/#short)

The films use simulated data to illustrate our vision for research across cohorts. As new observations
arrive at each site, an agent could follow up on a finding in one cohort by asking the same question
in others.

In our [synthetic demo](demo/README.md), an AI agent followed a clue from brain pathology to a
blood protein associated with slower memory decline. It found the same pattern in both APOE ε4
carriers and noncarriers, then confirmed it at a second simulated site.

<details>
<summary><strong>Try an open-ended challenge with Claude Code</strong></summary>

You'll need rootless Podman 4.6 or later and about 5 GB of disk space. On macOS, start
`podman machine` first. The [demo guide](demo/README.md) also covers Codex and reproducible runs.

```sh
git clone https://github.com/stasaki/cohort-airlock.git
cd cohort-airlock
demo/up.sh
~/cohort-airlock-demo/lab claude airlock-demo
```

Sign in to Claude and give it this prompt.

> Read TASK.md and do the task on your own.

When the agent finishes, exit the session and run these commands from the repository root.

```sh
demo/score.sh
demo/down.sh
```

</details>

## Two ways to work with a cohort

A site operator sets the [mode for each project](runner/README.md#project-modes) on the host,
which records each change. In both modes, the participant data directory stays
outside the agent's container.

| Project mode | What the agent does | How the analysis runs |
|---|---|---|
| **Autonomous** (default) | Selects variables, tests associations, scans panels, and chooses follow-up questions. | [airlock-questions](airlock-questions/) runs the site's registered analyses using built-in models. |
| **Interactive** (opt-in) | Explores file summaries through [airlock-stats](airlock-stats/) and develops custom code on synthetic data. | A researcher reviews the code and starts it in a [local runner](runner/README.md) with networking disabled. |

The site sets the rules for sharing results. [airlock_core](airlock_core/) checks for known
identifiers, suppresses small counts, and logs requests. For example, `describe_file` requires
at least 50 finite observations for each [numeric distribution](airlock-stats/README.md#numeric-distributions)
and checks distinct contributors when it recognizes ID columns.

## For research teams and developers

- **Set up a cohort.** Use the [configuration guide](docs/configuration.md) to define data sources,
  the registry, and local rules. See the [data policy template](docs/data-policy-template.md)
  and [design assumptions](docs/threat-model.md) for deployment planning.
- **Explore data formats.** [airlock-stats](airlock-stats/README.md) summarizes tables, R datasets,
  genetic and sequencing files, and [omics datasets](docs/omics-sidecar.md).
- **Develop a method.** The [Method SDK](method-sdk/README.md) provides a separate workspace for
  testing R methods on synthetic data, with [statistical qualification and two independent AI reviews](method-sdk/audit/README.md).
  See the [analysis roadmap](docs/autonomous-analysis-plan.md) for planned extensions.

<details>
<summary><strong>Start a project on a configured host</strong></summary>

Use Linux with Python 3.11+ and rootless Podman 4.6 or later. Copy
[`config/site.env.example`](config/site.env.example) to `config/site.env` and configure the
folders, cohort profile, questions registry, and source paths. Populate `Data/meta/sample_ids.txt`
with one identifier per line for every ID type in use.

```sh
runner/lab.sh setup
runner/lab.sh questions up
runner/lab.sh new project1
runner/lab.sh questions enable project1
runner/lab.sh build project1
runner/lab.sh claude project1
```

To enable Interactive mode, close the project's sessions and review the project on the host.

```sh
runner/lab.sh mode project1 --interactive
runner/lab.sh stats up
runner/lab.sh claude project1
```

After reviewing the analysis script, run it locally and export checked summaries to the project.

```sh
runner/lab.sh run project1 -- Rscript src/analysis.R
runner/lab.sh export project1
```

The [runner guide](runner/README.md) covers project folders, containers, and commands.

</details>

<details>
<summary><strong>Run the test suite</strong></summary>

The [tests](tests/) use synthetic data.

```sh
python -m venv .venv
.venv/bin/pip install -r airlock-stats/requirements.txt pytest
.venv/bin/python -m pytest
```

</details>

## License

[Apache License 2.0](LICENSE)
