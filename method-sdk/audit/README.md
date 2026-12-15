# Statistical qualification and independent AI reviews

Run these commands in a development workspace containing only synthetic inputs. No site
configuration is read. The production questions service does not load any draft or audit report.

## Offline qualification

```sh
runner/lab.sh method build             # once, requires network access
runner/lab.sh method new spearman      # skip for an existing draft
runner/lab.sh method qualify spearman  # no API keys or network access needed
```

For a renamed implementation use `method qualify my_fit --profile robust_linear`. A profile
fixes the input specification, output fields and ordered option combinations. Changing the
estimand or adding options requires a corresponding trusted protocol. A candidate cannot
choose its own thresholds. Unsupported profiles fail.

The host takes a snapshot of the source, manifest, tests and simulation code, pins the local
image ID and runs three disposable containers. The first runs the draft tests. The second
computes reference values with no draft R code. The third runs the candidate without its tests.
Each has a 240 second limit, 1 GiB of memory, no network or host mounts, a read-only image
and writable temporary space. The host validates the measurement stream and computes the verdict.
Run `method test` for author diagnostics if the test container fails.

### Protocol statistical-v1

For each allowed combination, [simulate.R](simulate.R) generates 1,000 null and 1,000 effect
samples of 300 observations with fixed seeds. The same seeds across options allow paired
comparisons. Reference fits use two separate seeds. The protocol checks repeatability,
invariance to planted vector names, rejection of missing values, constant exposure and, where
applicable, collinearity and separation.

| Profile | Null and alternative | Reference and interpretation |
|---|---|---|
| spearman | Independent uniform pairs, then half concordant or discordant in expectation | Ranked correlation, squared rank differences and a t approximation. Target ±0.5 according to tail. |
| robust_linear | Gaussian errors, slope 0 or 0.5 | MASS formula fit. The audit uses a normal approximation for the reported statistic. |
| firth_logistic | Binary logistic regression, log odds slope 0 or 0.5 | Mean bias reduction using brglm2 and Wald inference. |
| natural_spline | Linear mean, then added quadratic term | Nested-model F from residual sums of squares. No scalar effect or coverage target. |
| mediation | Exposure-to-mediator slope 0.6, second path 0 or 0.7 | Product of slopes with Sobel standard error. Target 0.42. Only one branch of the composite null is tested. |

The project uses these engineering thresholds in [score.py](score.py). All applicable checks
must pass for **every** combination.

- Require finite fields, correctly ordered complete runs and reference agreement at relative
  tolerance 1e-6 or absolute tolerance 1e-10.
- At p < 0.05, accept 29 through 74 rejections under the null (central 99.9% binomial interval).
  Check the entire null p-value distribution against uniform using a two-sided empirical CDF
  distance bound of sqrt(log(2000) / 2000).
- Require power of at least 80% for the specified effect. Where an effect is reported, its
  absolute mean bias must be at most 0.04. Where a standard error is reported, require
  91% to 98% coverage by nominal 95% normal intervals.

These checks address specific synthetic scenarios. Some references share a library with the
candidate. A passing result cannot rule out shared bugs, deliberate manipulation of the R
process, untested distributions or disclosure through numeric values. The SDK does not test
the production small-cell release policy or establish clinical or causal validity.

## Two external reviews

`audit` runs a fresh qualification and submits the same initial evidence to two providers only
after all statistical checks pass. `--send-for-review` authorizes submission, execution of
reviewer-generated R in isolated containers, and a return of structured results to the
respective reviewer. Review the source and test files for confidential information first.
A completed audit takes four to six API calls. Provider billing and retention policies apply.

For example, if GPT helped implement the method, supply two exact model IDs in the shell
variables below and configure the corresponding API keys outside the workspace.

```sh
runner/lab.sh method audit spearman --implemented-by gpt \
  --reviewer "$CLAUDE_MODEL" --reviewer "$GEMINI_MODEL" --send-for-review
```

| Family | Model ID prefix | Credential | API |
|---|---|---|---|
| claude | `claude-` | `ANTHROPIC_API_KEY` | [Messages](https://platform.claude.com/docs/en/api/messages/create) |
| gemini | `gemini-` | `GEMINI_API_KEY` | [GenerateContent](https://ai.google.dev/api/generate-content) |
| gpt | `gpt-` | `OPENAI_API_KEY` | [Responses](https://developers.openai.com/api/reference/resources/responses/methods/create) |

The operator must declare **all** families involved in implementation, including reused
template code. Reserve `--implemented-by human` for human-only work. This declaration is a
trust assumption. Two different remaining families must be available. The runner checks the
actual model ID from the API envelope against the requested ID. Aliases resolving to different
IDs fail. Each phase uses a fresh HTTPS request with no tools or shared chat history.
This uses provider APIs directly and does not use CLI login sessions.

### Dynamic tests

1. Each reviewer reads the draft and the shared evidence, then proposes a purpose and R code
   under the [challenge protocol](challenge.md). Require 2–8 labeled cases with different
   inputs and at least one numeric check. A text-only verdict cannot pass.
2. A disposable [generator](generate.R) runs the proposed code with a fixed seed, the SDK
   and the manifest. It has no copy of the method. The host validates case dimensions, finite
   numeric vectors, option indices, labels and expectations.
3. A fresh [evaluation container](evaluate.R) receives only the SDK, manifest, frozen method
   and numeric cases. It has no reviewer code, case labels or expected values. It runs each
   fit twice to check repeatability. Both containers use the pinned image and the same
   restrictions as qualification, with a 45 second timeout each.
4. The host [compares the outputs](dynamic.py) with the proposed ranges or statuses.
   Only the originating reviewer gets its test code, case sizes, expectations, observed
   aggregates and decisions. It can request one additional program. All rounds count.
5. The [final review](prompt.md) must identify the exact revision and execution digest,
   discuss the labeled tests and cover all six categories. The host blocks progression on
   a failed assertion even if a reviewer recommends passing. A timeout, malformed response,
   missing result or change of model also blocks progression.

For example, a reviewer can check a strong negative association and a degenerate outcome
with the Spearman template using these two probes.

```r
d <- synthetic_inputs(n = 120, seed = 17)
d$y <- -d$x + rnorm(120, sd = 0.02)
probe("negative", d, "effect", -1, -0.95)
d$y[] <- 1
probe("flat", d, "insufficient")
```

The host can enforce execution and compare results, but it cannot guarantee that a reviewer
chose meaningful test conditions. Inspect the test programs and assumptions before approval.

### Data sent to providers

The requests contain the phase instructions, method ID, profile, version hashes,
image ID, statistics and test evidence, `method.R`, `manifest.yaml`, `tests/*.R`, SDK R code,
the profile manifest, simulation code and Python scoring code. Comments count as source.
Evaluation requests also contain that reviewer's own dynamic test records. The runner does
not attach generated input vectors, `example.R`, raw stdout, environment variables, other
workspace files, the other reviewer's work or cohort data. Each API receives its own
credential in the HTTP headers. Shared evidence is limited to 128,000 encoded bytes and
each request's evidence to 256,000. Never put real observations, secrets or private site
settings in a draft.

## Results

Each attempt gets a fresh `method-audits/<id>/run-*/report.json` in the calling directory.
The runner records source and runtime identities, thresholds, per-combination results,
timestamps and review provenance, including requested and returned model IDs, protocol hashes,
findings and limitations. A failed request or malformed review blocks progression. Preserve the
source revision separately. The local report is unsigned, editable by its owner, and has no
authority to change site policy. Each review records model IDs and hashes per API call.
Inspect `reviews[].challenges[]` for the purpose, test source, checks and results. A copy of
each submitted program is saved alongside the report, e.g. `claude-round-1.R`. Treat it
as untrusted code. Do not source these files on the host.

| Status | Meaning |
|---|---|
| `incomplete` | Interrupted or still running. |
| `failed` | Check the stage, error, per-combination checks and individual reviews. |
| `statistics_passed` | Offline checks passed. No AI review was requested. |
| `pending_human_review` | All dynamic tests and both independent reviews passed on the same revision. |

Only the last two statuses exit successfully. Re-run after any change. Results from separate
attempts are never combined. No status grants permission to use real data.
