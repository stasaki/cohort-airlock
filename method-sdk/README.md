# Develop an R method on synthetic data

Use Python 3.11+ and rootless Podman. No site configuration, cohort, AI account or signing key is
needed. From the repository root, try a complete example.

```sh
runner/lab.sh method new spearman
runner/lab.sh method dev spearman
runner/lab.sh method test spearman
```

The first run builds a development image with R, yaml, MASS, splines and brglm2. This step needs
network access. To prepare the image in advance, run `runner/lab.sh method build`. Subsequent runs
reuse the local image. Edit the draft and repeat `dev` and `test` without rebuilding.

The draft lives in `./method-drafts/spearman/` relative to the calling directory. The repository
ignores this directory. Keep your own backup or version history for work you want to retain.
For a separate workspace, call `/path/to/cohort-airlock/runner/lab.sh` from there.

| File | What to edit |
|---|---|
| `method.R` | Implement `fit_method`. |
| `manifest.yaml` | Choose input types, output fields and complete allowed option combinations. |
| `example.R` | Change the seed, sample size, synthetic signal or options. Run with `dev`. |
| `tests/*.R` | Add assertions with `stopifnot()`. Run with `test`. |

## Pick a starting point

`new` uses the template matching the ID, falling back to Spearman for a new name. Use
`runner/lab.sh method new my_fit --from robust_linear` to choose explicitly. Existing drafts are
never overwritten. These are experimental examples for testing the API.

| Template | Example result | Test case |
|---|---|---|
| [spearman](templates/spearman/) | Rank correlation with approximate p value | Ties and constant values |
| [robust_linear](templates/robust_linear/) | Huber or bisquare M-estimate and standard error | Outlier and collinearity |
| [firth_logistic](templates/firth_logistic/) | Bias-reduced log odds coefficient and Wald test | Separation and a constant outcome |
| [natural_spline](templates/natural_spline/) | Partial F test for nonlinearity | Planted quadratic signal |
| [mediation](templates/mediation/) | Product of two linear coefficients with Sobel approximation | Planted indirect effect and collinearity |

## Draft API

The SDK calls `fit_method(x, y, options)`, adding named arguments `covariates` (numeric data frame)
and `mediator` (numeric vector) when requested. Inputs are finite, equal-length vectors with a
continuous exposure and continuous or 0/1 outcome. The first mapping in `allowed_combinations` is
the default. Use `[{}]` for a method with no options. Each override must supply a complete mapping.
For example, replace the contents of the Spearman draft's `example.R` with the following.

```r
d <- synthetic_inputs(n = 300, seed = 17)
d$y <- -d$x + rnorm(length(d$x))
print(run_method(d, list(alternative = "less")))
```

Return a plain named list of the declared finite numeric scalars. Available fields are `effect`,
`se`, `statistic`, `df` and `p`. Include at least one of `effect` or `statistic`. Use `unname()`
on named coefficients. A failed fit can return just `list(status = "insufficient")`,
`list(status = "rank_deficient")` or `list(status = "nonconverged")`.

`test` checks the output contract and repeats a synthetic fit for every allowed combination before
running your test files. For debugging trusted drafts in an R session on a separate development
machine with the required packages, start in the draft directory, then run the following.

```r
source("../../method-sdk/sdk.R")  # adjust for an external workspace
load_draft()
source("example.R")
test_draft()
```

## Isolation and limits

The CLI skips site settings and sends only the SDK script, manifest, method and selected example
or tests to a disposable non-root container over stdin. There are no project or data mounts.
The container has no network, a read-only image and writable temporary space. Use synthetic inputs
only. Source files and console output are developer-controlled and receive no disclosure screening.
Running R directly uses the host session's permissions and bypasses container isolation.

## Qualification and review

Once a draft is ready, run `runner/lab.sh method qualify spearman` for the offline statistical
suite. Run `runner/lab.sh method audit --help` for the separate workflow that repeats those
checks before requesting two external reviews. Each reviewer designs synthetic tests in R,
receives its own results and can request one additional round before giving a verdict.
See [audit protocol and data flow](audit/README.md)
for thresholds, model selection and the exact material sent to providers.

Neither command grants approval or registers methods with `airlock-questions`. The service still
accepts only `method = "default"`. Human signatures and production enforcement remain in the
[production plan](../docs/autonomous-analysis-plan.md).

To test the SDK itself, run `AIRLOCK_TEST_METHOD_PODMAN=1 python -m pytest tests/test_method_sdk.py tests/test_method_audit.py`
in the project's Python test environment. Build the SDK image first. This includes all five
templates in Podman and uses simulated responses for AI reviews.
