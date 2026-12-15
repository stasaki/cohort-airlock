# Draft API. This runs developer code on synthetic data, never in the questions service.
scalar <- function(x) {
  is.atomic(x) && !is.object(x) && is.null(attributes(x)) &&
    length(x) == 1L && !is.na(x) && (!is.numeric(x) || is.finite(x))
}

check_manifest <- function(m, id) {
  fields <- c("id", "version", "inputs", "outputs", "allowed_combinations")
  inputs <- c("exposure", "outcome", "covariates", "mediator")
  if (!is.list(m) || !identical(sort(names(m)), sort(fields)) || !identical(m$id, id) ||
      !is.character(m$version) || !scalar(m$version) || !nzchar(m$version))
    stop("check manifest fields, id and version")
  i <- m$inputs
  if (!is.list(i) || !identical(sort(names(i)), sort(inputs)) ||
      !identical(i$exposure, "continuous") || !scalar(i$outcome) ||
      !i$outcome %in% c("continuous", "binary") ||
      !all(vapply(i[c("covariates", "mediator")], function(x) scalar(x) && is.logical(x), logical(1))))
    stop("invalid input specification")
  if (!is.character(m$outputs) || !is.null(names(m$outputs)) || anyDuplicated(m$outputs) ||
      !any(m$outputs %in% c("effect", "statistic")) ||
      !all(m$outputs %in% c("effect", "se", "statistic", "df", "p")))
    stop("invalid output specification")
  combos <- m$allowed_combinations
  if (!is.list(combos) || !length(combos) || !is.null(names(combos))) stop("expected option combinations")
  for (opt in combos) {
    if (!is.list(opt) || length(names(opt)) != length(opt) || anyDuplicated(names(opt)) ||
        anyNA(names(opt)) || any(!nzchar(names(opt))) ||
        !setequal(names(opt), names(combos[[1]])) || !all(vapply(opt, scalar, logical(1))))
      stop("each combination must supply the same named scalar options")
  }
}

synthetic_inputs <- function(n = 200L, seed = 42L) {
  set.seed(seed)
  x <- rnorm(n)
  z <- rnorm(n)
  m <- 0.6 * x + rnorm(n)
  spec <- manifest$inputs
  signal <- 0.5 * x
  if (spec$covariates) signal <- signal + 0.4 * z
  if (spec$mediator) signal <- signal + 0.7 * m
  y <- if (spec$outcome == "binary") rbinom(n, 1, plogis(signal)) else signal + rnorm(n)
  inputs <- list(x = x, y = y)
  if (spec$covariates) inputs$covariates <- data.frame(z = z)
  if (spec$mediator) inputs$mediator <- m
  inputs
}

check_inputs <- function(inputs, spec) {
  fields <- c("x", "y", if (spec$covariates) "covariates", if (spec$mediator) "mediator")
  if (!is.list(inputs) || length(inputs) != length(fields) || !setequal(names(inputs), fields))
    stop("inputs do not match manifest")
  n <- length(inputs$x)
  vector_ok <- function(v) is.numeric(v) && is.null(dim(v)) && length(v) == n && all(is.finite(v))
  if (!n || !vector_ok(inputs$x) || !vector_ok(inputs$y) ||
      (spec$outcome == "binary" && !all(inputs$y %in% 0:1)) ||
      (spec$mediator && !vector_ok(inputs$mediator)))
    stop("expected finite vectors of equal length and the declared outcome type")
  if (spec$covariates && (!is.data.frame(inputs$covariates) || !ncol(inputs$covariates) ||
                         !all(vapply(inputs$covariates, vector_ok, logical(1)))))
    stop("expected a numeric covariate data frame")
}

check_result <- function(result, outputs) {
  if (!is.list(result) || is.object(result) || !identical(names(attributes(result)), "names"))
    stop("expected a plain named list")
  if (identical(names(result), "status")) {
    if (scalar(result$status) && result$status %in% c("insufficient", "rank_deficient", "nonconverged"))
      return(invisible(NULL))
    stop("unknown status")
  }
  if (length(result) != length(outputs) || !setequal(names(result), outputs) ||
      !all(vapply(result, function(v) is.numeric(v) && scalar(v), logical(1))))
    stop("expected the declared finite numeric scalars, without names or attributes")
  if (("p" %in% outputs && (result$p < 0 || result$p > 1)) ||
      ("se" %in% outputs && result$se < 0) || ("df" %in% outputs && result$df <= 0))
    stop("invalid p, se or df")
}

run_method <- function(inputs, options = manifest$allowed_combinations[[1]]) {
  allowed <- function(opt) {
    matches <- function(k) {
      a <- opt[[k]]
      b <- options[[k]]
      scalar(b) && (identical(a, b) || (is.numeric(a) && is.numeric(b) && a == b))
    }
    is.list(options) && length(options) == length(opt) && setequal(names(options), names(opt)) &&
      all(vapply(names(opt), matches, logical(1)))
  }
  if (!any(vapply(manifest$allowed_combinations, allowed, logical(1))))
    stop("option combination not allowed")
  check_inputs(inputs, manifest$inputs)
  result <- do.call(fit_method, c(inputs, list(options = options)))
  check_result(result, manifest$outputs)
  result
}

load_draft <- function(id = basename(getwd())) {
  spec <- yaml::read_yaml("manifest.yaml", eval.expr = FALSE)
  check_manifest(spec, id)
  assign("manifest", spec, envir = .GlobalEnv)
  source("method.R")
  if (!exists("fit_method", mode = "function")) stop("define fit_method in method.R")
}

test_draft <- function() {
  inputs <- synthetic_inputs()
  for (options in manifest$allowed_combinations) {
    result <- run_method(inputs, options)
    if (!is.null(result$status)) stop("expected a fit on synthetic data")
    if (!identical(result, run_method(inputs, options))) stop("inconsistent repeated fit")
  }
  cat("PASS synthetic fit and repeatability for all allowed combinations\n")
  for (file in list.files("tests", pattern = "[.]R$", full.names = TRUE)) {
    source(file, local = new.env(parent = .GlobalEnv))
    cat("PASS", file, "\n")
  }
}

if (sys.nframe() == 0L) {
  args <- commandArgs(trailingOnly = TRUE)
  load_draft(args[[2]])
  switch(args[[1]], dev = source("example.R"), test = test_draft(), stop("unknown action"))
}
