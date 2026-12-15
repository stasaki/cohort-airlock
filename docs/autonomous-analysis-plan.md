# Autonomous analysis with airlock-questions alone: plan

Parts 1 and 2 and the demo are implemented. Part 3 records the design agreed on 2026-12-12.
The [SDK audit workflow](../method-sdk/audit/README.md) supports statistical qualification and
two AI reviews for draft methods. Signed approvals, production method enforcement and the
additional site permission for custom code are **not yet implemented**.

## Two ways to use cohort-airlock

| | Autonomous analysis | Interactive analysis |
|---|---|---|
| People | none during the run: a task in, findings out | a person runs the agent's code and judges |
| Paths to the data | airlock-questions only (MCP) | airlock-stats, airlock-questions, the runner |
| What the agent can do | choose among the variables, models and populations the registry defines | write any code; a person runs it with `lab run` |
| Protection | structural: no code runs on the data; every answer is a fixed set of aggregate columns | checks and a person: ID scans, read_summary refusals, the person who runs the code |
| Good for | screens, reproducible association analyses, the demo | new methods, data cleaning, work for a paper |

In autonomous mode the agent cannot run its own code on the data. The registry defines variables,
derivations and named populations. The engine selects a built-in model and applies release rules
including minimum counts and ID scans. Named populations and minimum counts limit the risk of
identifying someone by combining results. Part 3 adds controls over the model implementations.

The agent runs in the lab's agent container for now (`lab claude <project>`), with airlock-questions only.
airlock-stats is not used in this mode: it can summarise any file, so the surface is wider. The descriptive
tools the agent needs (part 2) are in airlock-questions and cover registry variables and panels only.

## Part 1: omics panels, single features, scans, declared families in one call

### Panels in the registry

```json
"panels": {
  "proteins": {
    "label": "Blood protein panel", "file": "proteins.csv.gz", "key": "participant_id",
    "features": "^PX[0-9]{3}$", "contrast": "per unit",
    "outcome": {"model": "ols", "effect_scale": "difference", "covariate_sets": {"default": [...]}}
  }
}
```

- A panel is a wide person-level file: one row per person, the key column, one numeric column per feature.
  The file may be `.rds`, `.csv`, `.csv.gz`, `.tsv` or `.tsv.gz`; columns that do not match `features` are
  ignored. People without a row are missing for that panel.
- Feature names must be valid R names, must not be registry variable ids, and must not be sample IDs: a panel
  whose column names include a value of any source key is refused (a transposed file, samples as columns).
- The file is a registry source like the others for the data hash and the source file mapping.

### Questions about features

- `"x": "proteins:PX123"`: one feature as the exposure, against any registry outcome.
- `"x": "e4", "y": "proteins:PX123"`: one feature as the outcome, with the panel's `outcome` model and
  covariate sets.
- `"x": "proteins:*"` or `"y": "proteins:*"`: every feature of the panel, a scan (below).
- Modifiers, populations and covariate sets work as for registry variables.

For a few features of interest, declare them: `declare_family` with one question per feature, then
`run_family`. The family's fdr is over those features only.

### run_scan

`run_scan(spec)` fits one question per feature in a single engine call and records the scan as one entry of the
family: every feature's p value counts in `n_tests`. Each feature's rows pass the release check on their own; a
feature that fails is withheld alone. The answer is a summary (features, tested, insufficient, withheld, fdr
< 0.05 by direction) and the top rows by p (default 20, at most 50) in a compact form. All rows are in
`get_ledger` (`format: "csv"`; `fdr_below` and `top` filter the rows).

The time limit for a scan is `QUESTIONS_SCAN_TIMEOUT` (default 1800 s).

### run_family

`run_family(family)` fits every declared question of the family that has not run yet, in one engine call, and
returns a compact summary of each. Declared questions are stored with the question as asked, so they can be run
later.

## Part 2: descriptive tools in airlock-questions

- `describe_variable(variable, population)`: n and missing; for a continuous variable or a panel feature mean, SD
  and the 5/25/50/75/95th percentiles (no minimum or maximum; only from at least `min_n_model` values; ages above
  the privacy-rule limit as "90+"); for a categorical variable the count per level (counts below `min_cell` shown
  as "<min_cell", and a second level hidden when only one would be, so it cannot be worked out from the total);
  for a slope outcome people, visits per person, follow-up and the values at visits; for a time-to-event outcome
  people at risk, events and follow-up.
- `describe_panel(panel, population)`: number of features, people measured, people per feature, the missing
  fraction and the distribution of all values.

These replace airlock-stats' `describe_file` for the autonomous agent.

## Part 3: method qualification and approval

Today the [R engine](../airlock-questions/r/engine.R) accepts only `method = "default"` and
selects a model from the registry. The [Method SDK](../method-sdk/README.md) runs draft examples
and tests on synthetic inputs in a separate development container. Drafts cannot be selected by
the engine. The following rules describe the planned production workflow.

### What an approval covers

Each of `ols`, `logistic`, `ordinal_logistic`, `lmm_slope` and `cox` gets its own version and audit
history. The built-ins go through the same review as new methods. Resolve any default to a specific
implementation before checking permission, computing a cache key or recording a result.

A manifest lists input types, applicability conditions, defaults and the allowed combinations of
options. Reject unknown options, free-form formulas and unlisted combinations. For example, approving
HC3 and an interaction separately does not permit their use together.

Develop methods outside the analysis environment. The trusted engine prepares only the required
inputs, removes identifiers and runs each method in isolation without network or direct file access.
The method returns fixed numeric fields per requested term (effect, SE, statistic, df, p) and a
bounded status. The engine constructs output rows and applies disclosure checks. Numeric fields
can still encode information, so reviewers must inspect how the method computes them.

### Qualification and independent review

1. Run automated tests on synthetic data in isolation. Check statistical validity against a reference
   where available, including null simulations, bias and interval coverage where applicable. Test
   planted IDs in values, labels and errors, small cells, determinism, resource limits and denied
   file and network access. Exercise missing values, constant columns, separation and collinearity.
2. The audit runner invokes two reviewers from distinct model families, excluding any family used
   for implementation. Each independently reviews statistical validity, privacy, code safety,
   robustness, reproducibility and applicability. Give each the source, specification, synthetic
   fixtures and test evidence. Each reviewer writes synthetic R tests and evaluates its own
   results, with one optional follow-up round. The host runs test generation and method evaluation
   in separate disposable containers and checks assertions. Withhold real data and the other
   reviewer's work. A failed dynamic check blocks approval even if both AI verdicts say pass.
3. Record the tool and version, provider, model ID and family, time, protocol and prompt versions,
   findings, limitations and verdict for each attempt. Collect provenance from the runner where
   available. If independence cannot be established, approval is blocked. Retain failed reviews.
4. Require passing tests and two passes on the same revision before human review. A fix starts a
   new qualification cycle. Only a human can sign the approval.

### Signed approval and site permission

| Distribution | Human signer | Permission to run |
|---|---|---|
| Official, shipped with the package | Maintainer | Explicit site enablement |
| Local, retained at the site | Site administrator | Explicit site enablement |

Use **ML-DSA-65** alone for the initial approval format, following
[NIST FIPS 204](https://csrc.nist.gov/pubs/fips/204/final). Sign a canonical record binding the
format version, algorithm, signer key ID, scope, approval time, method ID and version to digests
of the source, manifest, engine, dependencies, runtime image, test evidence, both reviews and
the audit protocol. Keep signing keys and site policy outside agent containers.

The site pins trusted public keys and their permitted scopes independently of the method package.
Verify the signature, signer scope and installed artifact digests. Reject missing or unsupported
formats, algorithms and keys. Future algorithms require an explicit verifier and site policy update.
Never retry a failed check with a weaker scheme. A valid signature alone cannot enable a method.

### Execution and provenance

Check approval, revocation, site enablement and applicability for each question, including scans
and every member of a declared family. Recheck before returning cached results. Bind the resolved
method, implementation digest and effective options to the analysis identity. Record the approval
ID, method version, options and execution context in the ledger. Track exports for impact review.

Autonomous projects can only run approved and enabled methods. Interactive access permits checked
summaries and development on dummy data. Running custom code on real data additionally requires a
separate site permission (off by default) and a human to review and start the run. Record the code
digest, operator, time and execution context. Agents cannot change any of these permissions.

### Requalification and revocation

Approvals have no scheduled expiry. Suspend affected approvals on relevant changes or incidents.
Source, option, applicability, R or dependency changes require full qualification. Reassess affected
methods after engine changes, vulnerabilities or material audit protocol revisions. Recheck disclosure
controls after privacy rule changes and applicability after data updates. Documentation-only edits
and new reviewer model releases alone do not trigger a new audit.

Block new runs on suspension or revocation. Retain the audit trail. Apply the same historical access
decision to cached responses, ledger views and exports, including derived family summaries.

| Reason | Historical access |
|---|---|
| Superseded version | Label the old version |
| Statistical defect | Warn and recommend reanalysis |
| Privacy incident | Block access pending investigation |
| Security incident | Block by default pending investigation |
| Requalification pending | Restrict according to risk |

Identify affected projects, analyses, families and exports by method revision. Previously exported
copies cannot be recalled by the server.

### Before implementation

Specify the exact signed bytes and test vectors, key rotation and revocation distribution for
offline sites, and migration of existing ledger entries without signed approvals.

## Demo

The demo is an autonomous-analysis demo (`demo/up.sh`): the agent gets airlock-questions only, its own task and
rules, and permission to call the questions tools and write its notes and findings without asking. It can solve
the puzzle with airlock-questions alone, proteins included: on 2026-12-05 a client using only these tools found all
15 planted effects of a random seed, with no false positives, and left out both traps (the age-confounded exposure
and the age-only protein, which show only without age adjustment). `demo/up.sh --interactive` switches to the
interactive mode (airlock-stats, the runner and its task); the leak scenes are in that section of the README.
