# One request per process: a JSON object on stdin, a JSON object on stdout. Run by the server (engine.py) as
#   Rscript --vanilla cli.R
# Request:  {"mode": "info" | "canonical" | "support" | "run" | "describe", "registry": path, "source_files": {source or panel: path},
#            "specs": [question, ...], "rules": {min_cell, min_n_model, min_ordinal_level, digit_run,
#            message_length, ...}, "key_names": [column names that hold IDs]}
# Response: {"ok": true, "engine": {...}, "results": [{"ok": true, "canonical": {...}, "spec_id": "...",
#            "rows": [...], "counts": {...}, "cell_hits": {...}} | (a panel scan, "<panel>:*")
#            {"ok": true, ..., "parts": [{"feature": ..., "rows", "counts", "cell_hits"}, ...]} (support: "scan":
#            {n_features, n_min, n_max}) | {"ok": false, "error_class": "invalid_spec",
#            "message": "..."} | {"ok": false, "error_class": "fit" | "internal"}]}
#           or {"ok": false, "error_class": "request" | "registry" | "data" | "internal", "message": ...}
# Numbers are at full precision (unformatted). Only messages written by the engine from registry ids and the
# question (invalid_spec, registry, request) are returned; any other message can quote data and goes to stderr,
# which the server keeps in its own log. Everything the engine prints goes to stderr, so stdout holds only the
# response. Individual-level data exists only in this process while it runs.

sink(stderr())
args <- commandArgs(trailingOnly = FALSE)
here <- dirname(normalizePath(sub("^--file=", "", args[grep("^--file=", args)][1])))
suppressPackageStartupMessages({
  source(file.path(here, "release.R"))
  source(file.path(here, "engine.R"))
})

respond <- function(x) {
  sink()
  cat(jsonlite::toJSON(x, auto_unbox = TRUE, null = "null", na = "null", digits = NA, dataframe = "rows"))
  quit(save = "no", status = 0L)
}
fail <- function(class, message = NULL) respond(list(ok = FALSE, error_class = class, message = message))
log_error <- function(where, e) message("airlock-questions engine: ", where, ": ", conditionMessage(e))

engine_info <- function() {
  files <- sort(file.path(here, c("cli.R", "engine.R", "release.R")), method = "radix")
  packages <- c("jsonlite", "openssl", "survival", "MASS", "lme4")
  versions <- vapply(packages, function(p) as.character(utils::packageVersion(p)), character(1))
  h <- openssl::sha256(c(do.call(c, lapply(files, function(f) readBin(f, "raw", file.size(f)))),
                         charToRaw(paste(R.version.string, paste(packages, versions, collapse = ";")))))
  list(engine_hash = paste0(h), r_version = R.version.string, packages = as.list(versions))
}

counts_json <- function(counts) {
  lapply(counts, function(v) {
    if (is.null(v)) return(NULL)
    if (length(v) == 1L && is.null(names(v)) && !inherits(v, "table")) return(as.integer(v))
    I(as.integer(unname(c(v))))
  })
}

request <- tryCatch(jsonlite::fromJSON(paste(readLines(file("stdin"), warn = FALSE), collapse = "\n"),
                                       simplifyVector = FALSE),
                    error = function(e) fail("request", "The request is not valid JSON."))
mode <- request$mode
if (!is.character(mode) || !mode %in% c("info", "canonical", "support", "run", "describe"))
  fail("request", "Unknown mode.")
info <- engine_info()
if (mode == "info") respond(list(ok = TRUE, engine = info))

registry <- tryCatch(load_registry(request$registry), error = function(e) fail("registry", conditionMessage(e)))
specs <- request$specs
if (!is.list(specs) || !is.null(names(specs))) fail("request", "specs must be a list of questions.")
if (mode == "describe") {  # describe_variable / describe_panel: aggregates of one variable, feature or panel
  checked <- lapply(specs, function(spec) tryCatch(check_description(spec, registry), error = function(e)
    list(error = conditionMessage(e))))
  if (all(vapply(checked, function(x) !is.null(x$error), logical(1))))
    respond(list(ok = TRUE, engine = info, results = lapply(checked, function(x)
      list(ok = FALSE, error_class = "invalid_spec", message = x$error))))
  data <- tryCatch(prepare_data(registry, request$source_files, info$engine_hash), error = function(e) {
    log_error("prepare_data", e)
    fail("data")
  })
  results <- lapply(checked, function(spec) {
    if (!is.null(spec$error)) return(list(ok = FALSE, error_class = "invalid_spec", message = spec$error))
    ref <- if (is.null(spec$variable)) NULL else panel_ref(spec$variable, registry)
    if (!is.null(ref) && !ref$feature %in% data$panels[[ref$panel]]$features)
      return(list(ok = FALSE, error_class = "invalid_spec",
                  message = paste0("Panel ", ref$panel, " has no feature ", ref$feature)))
    tryCatch(c(list(ok = TRUE, request = spec), describe_data(spec, data)), error = function(e) {
      log_error("describe", e)
      list(ok = FALSE, error_class = "internal")
    })
  })
  respond(list(ok = TRUE, engine = info, data_version = data$data_version, data_hash = data$data_hash,
               results = results))
}

canonical <- lapply(specs, function(spec) tryCatch(canonical_spec(spec, registry), error = function(e)
  list(error = conditionMessage(e))))

data <- NULL
if (mode != "canonical") {
  data <- tryCatch(prepare_data(registry, request$source_files, info$engine_hash), error = function(e) {
    log_error("prepare_data", e)
    fail("data")
  })
}
rules <- request$rules
keys <- unique(c(unlist(request$key_names), vapply(registry$sources, "[[", character(1), "key"),
                 vapply(registry$panels, "[[", character(1), "key")))

model_json <- function(model) list(formula = if (is.null(model$formula)) NULL else deparse1(model$formula),
                                   covariates = I(model$covars), population = model$population)

# A question about a panel: one feature, or every feature (a scan: one part per feature, each with its own rows,
# counts and key scan, so the server can release or withhold each feature on its own).
panel_result <- function(q, out) {
  features <- panel_features(q$spec, data)
  if (mode == "support") {
    models <- lapply(features, function(f) feature_question(q, data, rules, f, "support"))
    if (!q$spec$panel$scan) {
      out$counts <- counts_json(models[[1]]$counts)
      out$model <- model_json(models[[1]])
      return(out)
    }
    n <- vapply(models, function(m) as.numeric(m$counts$n), numeric(1))
    out$scan <- list(n_features = length(features), n_min = min(n), n_max = max(n))
    out$model <- model_json(models[[1]])
    return(out)
  }
  results <- lapply(features, function(f) feature_question(q, data, rules, f))
  hits <- scan_ids_parts(lapply(results, "[[", "rows"), data$ids, keys)
  if (!q$spec$panel$scan) {
    out$rows <- results[[1]]$rows
    out$counts <- counts_json(results[[1]]$counts)
    out$cell_hits <- hits[[1]]
    return(out)
  }
  out$parts <- Map(function(f, r, h) list(feature = f, rows = r$rows, counts = counts_json(r$counts),
                                          cell_hits = h), features, results, hits)
  names(out$parts) <- NULL
  out
}

results <- lapply(canonical, function(q) {
  if (!is.null(q$error)) return(list(ok = FALSE, error_class = "invalid_spec", message = q$error))
  out <- list(ok = TRUE, canonical = q$spec, spec_id = q$spec_id)
  if (mode == "canonical") return(out)
  ref <- q$spec$panel
  if (!is.null(ref) && !ref$scan && !ref$feature %in% data$panels[[ref$panel]]$features)
    return(list(ok = FALSE, error_class = "invalid_spec",
                message = paste0("Panel ", ref$panel, " has no feature ", ref$feature)))
  tryCatch({
    if (!is.null(ref)) {
      out <- panel_result(q, out)
    } else if (mode == "support") {
      model <- model_support(q$spec, data)  # the same complete cases as support_counts(), without a fit
      out$counts <- counts_json(model$counts)
      out$model <- model_json(model)
    } else {
      result <- run_spec(q, data, rules)
      out$rows <- result$rows
      out$counts <- counts_json(result$counts)
      out$cell_hits <- scan_ids(result$rows, data$ids, keys)
    }
    out
  }, error = function(e) {
    log_error(paste(mode, q$spec_id), e)
    list(ok = FALSE, error_class = if (mode == "run") "fit" else "internal", spec_id = q$spec_id)
  })
})
respond(list(ok = TRUE, engine = info, data_version = data$data_version, data_hash = data$data_hash,
             results = results))
