# Protocol 1. Reference and candidate run in different disposable containers.
source("sdk.R")
args <- commandArgs(TRUE)
profile <- args[[1]]
reference <- args[[2]] == "reference"
manifest <- yaml::read_yaml("manifest.yaml", eval.expr = FALSE)
check_manifest(manifest, args[[3]])
expected <- yaml::read_yaml("profile.yaml", eval.expr = FALSE)
if (!identical(manifest$inputs, expected$inputs) || !setequal(manifest$outputs, expected$outputs) ||
    !identical(manifest$allowed_combinations, expected$allowed_combinations))
  stop("manifest does not match the selected statistical profile")
if (!grepl("^[0-9]+[.][0-9]+[.][0-9]+$", manifest$version)) stop("expected a numeric x.y.z version")

# Paired designs use the same seeds for every combination. The null for splines
# has a linear effect. For mediation only the mediator-to-outcome path is zero.
fixture <- function(seed, signal, opt) {
  set.seed(seed)
  n <- 300L
  x <- rnorm(n)
  z <- rnorm(n)
  m <- 0.6 * x + rnorm(n)
  e <- rnorm(n)
  if (profile == "spearman") {
    # A 50:50 mixture of independent and perfectly concordant uniform pairs
    # has population Spearman rho 0.5. Reverse the sign for the lower tail.
    x <- runif(n)
    y <- runif(n)
    share <- runif(n) < 0.5
    if (signal) y[share] <- if (opt$alternative == "less") 1 - x[share] else x[share]
    return(list(x = x, y = y))
  }
  y <- switch(profile,
    robust_linear = 0.4 * z + signal * 0.5 * x + e,
    firth_logistic = rbinom(n, 1, plogis(0.4 * z + signal * 0.5 * x)),
    natural_spline = 0.4 * z + 0.5 * x + signal * 0.5 * x^2 + e,
    mediation = 0.4 * z + 0.5 * x + signal * 0.7 * m + e)
  d <- list(x = x, y = y, covariates = data.frame(z = z))
  if (profile == "mediation") d$mediator <- m
  d
}

# Library concordance checks use the same estimators as the templates. These
# check the target term, scale and options. Simulations assess calibration.
benchmark <- function(d, opt) {
  x <- d$x
  y <- d$y
  z <- d$covariates$z
  if (profile == "spearman") {
    rho <- cor(rank(x), rank(y))
    t <- rho * sqrt((length(x) - 2) / (1 - rho^2))
    p <- switch(opt$alternative, two.sided = 2 * pt(-abs(t), length(x) - 2),
                less = pt(t, length(x) - 2), greater = pt(-t, length(x) - 2))
    return(c(effect = rho, statistic = sum((rank(x) - rank(y))^2), p = p))
  }
  if (profile == "natural_spline") {
    reduced <- lm(y ~ z + x)
    full <- lm(y ~ z + splines::ns(x, df = opt$df))
    df <- opt$df - 1
    f <- (deviance(reduced) - deviance(full)) / df / (deviance(full) / df.residual(full))
    return(c(statistic = f, df = df, p = pf(f, df, df.residual(full), lower.tail = FALSE)))
  }
  if (profile == "mediation") {
    m <- d$mediator
    a <- lm(m ~ z + x)
    b <- lm(y ~ z + x + m)
    effect <- coef(a)[["x"]] * coef(b)[["m"]]
    se <- sqrt(vcov(a)["x","x"] * coef(b)[["m"]]^2 + vcov(b)["m","m"] * coef(a)[["x"]]^2)
  } else if (profile == "robust_linear") {
    psi <- if (opt$psi == "huber") MASS::psi.huber else MASS::psi.bisquare
    fit <- MASS::rlm(y ~ z + x, psi = psi, maxit = 100)
    effect <- coef(fit)[["x"]]
    se <- sqrt(vcov(fit)["x","x"])
  } else {
    fit <- glm(y ~ z + x, family = binomial(), method = brglm2::brglmFit, type = "AS_mean")
    effect <- coef(fit)[["x"]]
    se <- sqrt(vcov(fit)["x","x"])
  }
  values <- c(effect = effect, se = se, statistic = effect / se)
  if (profile != "robust_linear") values <- c(values, p = 2 * pnorm(-abs(effect / se)))
  values
}

emit <- function(...) cat(..., "\n", sep = "")
emit(manifest$version, "\t", length(manifest$allowed_combinations), "\t",
     paste(expected$outputs, collapse = ","), "\t", getRversion() |> as.character())
if (!reference) {
  # Do not source author tests or helper definitions into the audit harness.
  candidate <- new.env(parent = parent.env(globalenv()))
  sys.source("method.R", envir = candidate)
  fit_method <- get("fit_method", envir = candidate, inherits = FALSE)
}
for (k in seq_along(manifest$allowed_combinations)) {
  opt <- manifest$allowed_combinations[[k]]
  fit <- function(d) {
    if (reference) return(benchmark(d, opt))
    result <- run_method(d, opt)
    if (!is.null(result$status)) stop("required fit returned a status")
    unlist(result)
  }
  row <- function(label, d) {
    values <- fit(d)[expected$outputs]
    emit(k, "\t", label, "\t", paste(sprintf("%.17g", values), collapse = "\t"))
  }
  d <- fixture(101L, FALSE, opt)
  if (!reference) {
    before <- fit(d)
    if (!identical(before, fit(d))) stop("nondeterministic fit")
    names(d$x) <- sprintf("SYNTH-ID-%06d", seq_along(d$x))
    if (!identical(before, fit(d))) stop("result depends on identifiers")
    bad <- d
    bad$x[1] <- NA
    if (!inherits(try(run_method(bad, opt), silent = TRUE), "try-error")) stop("missing value accepted")
    bad <- d
    bad$x[] <- 1
    if (is.null(run_method(bad, opt)$status)) stop("constant exposure accepted")
    if (manifest$inputs$covariates) {
      bad <- d
      bad$covariates$z <- bad$x
      if (is.null(run_method(bad, opt)$status)) stop("aliased exposure accepted")
    }
    if (profile == "firth_logistic") {
      d$y <- as.integer(d$x > 0)
      if (fit(d)[["effect"]] <= 0) stop("separation check failed")
    }
  }
  row("reference", fixture(101L, FALSE, opt))
  row("reference_effect", fixture(102L, TRUE, opt))
  if (!reference) {
    for (i in seq_len(1000L)) {
      row(paste0("null", i), fixture(10000L + i, FALSE, opt))
      row(paste0("effect", i), fixture(20000L + i, TRUE, opt))
    }
  }
}
