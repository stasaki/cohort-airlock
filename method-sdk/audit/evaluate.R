# Inputs are tab-separated numeric vectors. No reviewer code or expectations here.
source("sdk.R")
manifest <- yaml::read_yaml("manifest.yaml", eval.expr = FALSE)
check_manifest(manifest, commandArgs(TRUE)[[1]])
candidate <- new.env(parent = parent.env(globalenv()))
sys.source("method.R", envir = candidate)
fit_method <- get("fit_method", envir = candidate, inherits = FALSE)
cases <- readLines("cases.tsv")
for (index in seq_along(cases)) {
  parts <- strsplit(cases[[index]], "\t", fixed = TRUE)[[1]]
  option <- manifest$allowed_combinations[[as.integer(parts[1])]]
  columns <- lapply(strsplit(parts[-1], ",", fixed = TRUE), as.numeric)
  inputs <- list(x = columns[[1]], y = columns[[2]])
  if (manifest$inputs$mediator) inputs$mediator <- columns[[3]]
  extra <- columns[-seq_len(length(inputs))]
  if (length(extra)) {
    names(extra) <- paste0("z", seq_along(extra))
    inputs$covariates <- as.data.frame(extra)
  }
  result <- run_method(inputs, option)
  if (!identical(result, run_method(inputs, option))) stop("non-repeatable result")
  if (!is.null(result$status)) {
    fields <- result$status
  } else {
    fields <- paste0(manifest$outputs, "=", sprintf("%.17g", unlist(result[manifest$outputs])))
  }
  cat(paste(c(index, fields), collapse = "\t"), "\n", sep = "")
}
