# The reviewer gets the SDK's synthetic generator and manifest, never the candidate.
source("sdk.R")
manifest <- yaml::read_yaml("manifest.yaml", eval.expr = FALSE)
check_manifest(manifest, commandArgs(TRUE)[[1]])
set.seed(4159)

# One line per probe. Only finite numeric columns can cross into the fit container.
probe <- function(label, inputs, field, lower = 0, upper = lower, combination = 1L) {
  check_inputs(inputs, manifest$inputs)
  stopifnot(length(label) == 1L, grepl("^[a-zA-Z][a-zA-Z0-9_]{0,39}$", label),
            length(field) == 1L, length(combination) == 1L,
            combination %in% seq_along(manifest$allowed_combinations))
  if (field %in% manifest$outputs) {
    stopifnot(is.numeric(lower), is.numeric(upper), length(lower) == 1L,
              length(upper) == 1L, is.finite(lower), is.finite(upper), lower <= upper)
  } else {
    stopifnot(field %in% c("insufficient", "rank_deficient", "nonconverged"))
    lower <- upper <- 0
  }
  columns <- c(list(inputs$x, inputs$y), if (manifest$inputs$mediator) list(inputs$mediator),
               if (manifest$inputs$covariates) as.list(inputs$covariates))
  csv <- function(x) paste(sprintf("%.17g", x), collapse = ",")
  cat(paste(c(label, combination, field, csv(lower), csv(upper),
              vapply(columns, csv, character(1))), collapse = "\t"), "\n", sep = "")
}
sys.source("reviewer.R", envir = new.env())
