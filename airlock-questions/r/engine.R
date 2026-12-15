# airlock-questions engine: turns a valid question into fitted aggregate rows. Cohort-agnostic: everything
# cohort-specific comes from the registry (registry/schema.json). Ported from the prototype engine; the model code
# (derivations, complete cases, model fits, inference, warning capture) is unchanged, so results are identical.
# Changes: prepare_data() reads the source files it is given (paths from site config, not from the registry),
# hashes them with SHA-256, and takes the engine hash from cli.R. Helpers from release.R: source_ids(),
# sanitize_text(), format_number().
#
# Registry identifiers used in formulas are single R names. A question can only
# select these names, never supply a formula or a filter expression.
is_string <- function(x) is.character(x) && length(x) == 1L && !is.na(x) && nzchar(x)

require_fields <- function(object, fields, where) {
  missing <- setdiff(fields, names(object))
  if (length(missing)) stop(where, " missing ", paste(missing, collapse = ", "), call. = FALSE)
}

registry_strings <- function(x, field, empty = FALSE) {
  if (!is.list(x) || !is.null(names(x)) || (!empty && !length(x)) ||
      !all(vapply(x, is_string, logical(1))) || anyDuplicated(x))
    stop("Expected a list of distinct strings in ", field, call. = FALSE)
  vapply(x, identity, character(1))
}

variables_with_role <- function(registry, role) {
  names(Filter(function(v) role %in% v$roles, registry$variables))
}

load_registry <- function(path) {
  bytes <- readBin(path, "raw", file.size(path))
  r <- jsonlite::fromJSON(rawToChar(bytes), simplifyVector = FALSE)
  require_fields(r, c("cohort", "sources", "base_population", "populations",
                      "variables", "outcomes", "modifiers", "population_template"), "registry")
  require_fields(r$cohort, c("id", "label", "registry_version"), "cohort")
  check_name <- function(x) {
    if (!is_string(x) || x != make.names(x) || !grepl("^[A-Za-z][A-Za-z0-9._]*$", x))
      stop("Invalid column or variable name", call. = FALSE)
  }
  for (source in r$sources) {
    require_fields(source, c("key", "grain", "file", "label"), "source")
    if (!source$grain %in% c("person", "visit") || basename(source$file) != source$file)
      stop("Invalid source grain or filename", call. = FALSE)
    if (source$grain == "visit") require_fields(source, "time", "visit source")
  }
  if (sum(vapply(r$sources, function(s) s$grain == "person", logical(1))) != 1L)
    stop("Expected one person-grain source", call. = FALSE)
  require_fields(r$populations, "all", "populations")
  for (pop in c(list(r$base_population), r$populations)) {
    require_fields(pop, c("label", "filter"), "population")
    for (filter in pop$filter) {
      require_fields(filter, c("column", "in"), "population filter")
      registry_strings(filter[["in"]], "population filter")
    }
  }
  if (!is_string(r$population_template) || !grepl("{label}", r$population_template, fixed = TRUE))
    stop("Population template requires {label}", call. = FALSE)

  for (id in names(r$variables)) {
    check_name(id)
    v <- r$variables[[id]]
    require_fields(v, c("label", "roles", "type", "derivation"), id)
    v$roles <- registry_strings(v$roles, "roles")
    if (!all(v$roles %in% c("exposure", "covariate", "outcome"))) stop("Unknown role in ", id)
    if (!v$type %in% c("binary", "continuous", "ordinal", "categorical", "time_to_event"))
      stop("Unknown variable type in ", id)
    if ("exposure" %in% v$roles) {
      require_fields(v, "contrast", id)
      if (!v$type %in% c("binary", "continuous")) stop("Unsupported exposure type in ", id)
    }
    d <- v$derivation
    require_fields(d, c("source", "kind"), id)
    if (!d$source %in% names(r$sources)) stop("Unknown derivation source in ", id)
    if (!is_string(d$kind)) stop("Unknown derivation kind in ", id)
    fields <- switch(d$kind,
      numeric = "column", binary_levels = , factor = , ordinal = c("column", "levels"),
      map = c("column", "levels", "map"), slope = c("value", "baseline"),
      time_to_event = c("status", "levels", "at_risk_at_baseline", "event", "censor", "require_followup"),
      stop("Unknown derivation kind in ", id, call. = FALSE))
    require_fields(d, fields, id)
    visit <- d$kind %in% c("slope", "time_to_event")
    if (visit != (r$sources[[d$source]]$grain == "visit") || (visit && !identical(v$roles, "outcome")))
      stop("Incompatible derivation and source grain in ", id)
    if (v$type %in% c("binary", "ordinal", "categorical", "time_to_event"))
      require_fields(d, "levels", id)
    if ("levels" %in% fields) d$levels <- registry_strings(d$levels, "levels")
    if (d$kind == "binary_levels" && length(d$levels) != 2L) stop("Expected two levels in ", id)
    if (d$kind == "map") {
      if (!setequal(names(d$map), d$levels)) stop("Map must cover exactly the declared levels in ", id)
      d$map <- vapply(d$map, function(value) {
        if (is.null(value)) return(NA_integer_)
        if (!is.numeric(value) || length(value) != 1L || value != as.integer(value))
          stop("Expected integer or null mapping in ", id)
        as.integer(value)
      }, integer(1))
      if (v$type == "binary" && !all(na.omit(d$map) %in% 0:1))
        stop("Binary map values must be zero, one or null in ", id)
    }
    if (d$kind == "slope") {
      check_name(d$value)
      if (d$baseline != "first_dated_visit") stop("Unknown baseline in ", id)
    }
    if (d$kind == "time_to_event") {
      for (key in c("at_risk_at_baseline", "event", "censor")) {
        d[[key]] <- registry_strings(d[[key]], key, empty = key == "censor")
        if (!all(d[[key]] %in% d$levels)) stop("Unknown endpoint level in ", id)
      }
      if (!is.logical(d$require_followup) || length(d$require_followup) != 1L)
        stop("Expected boolean require_followup in ", id)
    }
    v$derivation <- d
    r$variables[[id]] <- v
  }
  if (!setequal(names(r$outcomes), variables_with_role(r, "outcome")))
    stop("Outcome definitions must match variables with the outcome role")
  for (id in names(r$outcomes)) {
    o <- r$outcomes[[id]]
    require_fields(o, c("model", "effect_scale", "covariate_sets"), id)
    if (!o$model %in% c("ols", "ordinal_logistic", "logistic", "lmm_slope", "cox"))
      stop("Unknown model in ", id)
    response <- r$variables[[id]]
    expected <- switch(o$model, ols = , lmm_slope = "continuous", logistic = "binary",
                       ordinal_logistic = "ordinal", cox = "time_to_event")
    if (response$type != expected || (response$derivation$kind == "slope") != (o$model == "lmm_slope"))
      stop("Incompatible outcome and model in ", id)
    require_fields(o$covariate_sets, "default", id)
    o$covariate_sets <- lapply(o$covariate_sets, registry_strings, field = "covariate set", empty = TRUE)
    for (covars in o$covariate_sets) {
      if (!all(covars %in% variables_with_role(r, "covariate")))
        stop("Unknown variable or missing covariate role in covariate set for ", id, call. = FALSE)
    }
    r$outcomes[[id]] <- o
  }
  if ("none" %in% names(r$modifiers)) stop("Modifier id 'none' is reserved")
  for (m in r$modifiers) {
    require_fields(m, c("variable", "column", "reference", "other", "interaction_label"), "modifier")
    check_name(m$column)
    if (!m$variable %in% names(r$variables)) stop("Unknown modifier variable: ", m$variable)
    if (m$column %in% names(r$variables) && m$column != m$variable)
      stop("Modifier column would overwrite another variable: ", m$column)
    v <- r$variables[[m$variable]]
    if (!(v$type == "binary" || (v$derivation$kind == "factor" && length(v$derivation$levels) == 2L)))
      stop("Modifier must be binary: ", m$variable)
    if (!all(names(m$not_applicable_with) %in% variables_with_role(r, "exposure")))
      stop("Unknown exposure in not_applicable_with")
  }
  for (id in names(r$panels)) {
    check_name(id)
    p <- r$panels[[id]]
    require_fields(p, c("label", "file", "key", "features", "contrast", "outcome"), id)
    if (id %in% c(names(r$sources), names(r$variables))) stop("Panel id is a source or variable id: ", id)
    if (basename(p$file) != p$file || !grepl("\\.(rds|csv|tsv|csv\\.gz|tsv\\.gz)$", p$file))
      stop("Invalid panel filename in ", id)
    check_name(p$key)
    if (!is_string(p$features) || inherits(try(grepl(p$features, ""), silent = TRUE), "try-error"))
      stop("Invalid feature pattern in ", id)
    o <- p$outcome
    require_fields(o, c("model", "effect_scale", "covariate_sets"), id)
    if (!identical(o$model, "ols")) stop("A panel outcome is modelled with ols: ", id)
    require_fields(o$covariate_sets, "default", id)
    o$covariate_sets <- lapply(o$covariate_sets, registry_strings, field = "covariate set", empty = TRUE)
    for (covars in o$covariate_sets) {
      if (!all(covars %in% variables_with_role(r, "covariate")))
        stop("Unknown variable or missing covariate role in covariate set for ", id, call. = FALSE)
    }
    p$outcome <- o
    r$panels[[id]] <- p
  }
  r$registry_hash <- paste0(openssl::sha256(bytes))
  r$path <- path
  r
}

# ---------------------------------------------------------------- panels
# A panel is a wide person-level file (one row per person, a key column, one numeric column per feature). A
# question names a feature as "<panel>:<feature>" (x or y), or every feature as "<panel>:*" (a scan).
PANEL_REF <- "^([A-Za-z][A-Za-z0-9._]*):([A-Za-z][A-Za-z0-9._]*|\\*)$"

panel_ref <- function(id, registry) {
  if (!is_string(id) || !grepl(PANEL_REF, id)) return(NULL)
  panel <- sub(PANEL_REF, "\\1", id)
  feature <- sub(PANEL_REF, "\\2", id)
  if (!panel %in% names(registry$panels)) stop("Unknown panel: ", panel, call. = FALSE)
  if (feature != "*" && !grepl(registry$panels[[panel]]$features, feature))
    stop("Not a feature name of panel ", panel, ": ", feature, call. = FALSE)
  list(panel = panel, feature = feature, scan = feature == "*")
}

read_panel_file <- function(path) {
  if (grepl("\\.rds$", path)) return(as.data.frame(readRDS(path)))
  sep <- if (grepl("\\.tsv(\\.gz)?$", path)) "\t" else ","
  utils::read.table(path, header = TRUE, sep = sep, quote = "\"", comment.char = "", check.names = FALSE,
                    stringsAsFactors = FALSE, na.strings = c("", "NA"))
}

# The feature values of each panel, aligned with the person frame (NA for people without a row). Refuses a panel
# whose feature names include an ID (a transposed file) or clash with the names the engine uses.
prepare_panels <- function(registry, panel_paths, person, ids) {
  reserved <- c("person", "time", "event", names(registry$variables),
                vapply(registry$modifiers, "[[", character(1), "column"))
  lapply(setNames(names(registry$panels), names(registry$panels)), function(id) {
    p <- registry$panels[[id]]
    raw <- read_panel_file(panel_paths[[id]])
    if (!p$key %in% names(raw)) stop("Missing panel key column in ", id, call. = FALSE)
    key <- as.character(raw[[p$key]])
    if (anyNA(key) || anyDuplicated(key)) stop("Panel key must be unique and nonmissing in ", id, call. = FALSE)
    columns <- setdiff(names(raw), p$key)
    if (any(columns %in% c(ids, key))) stop("Panel column names include sample IDs in ", id, call. = FALSE)
    features <- sort(columns[grepl(p$features, columns)], method = "radix")
    if (!length(features)) stop("No feature columns in panel ", id, call. = FALSE)
    if (any(features != make.names(features)) || any(features %in% reserved))
      stop("Invalid or reserved feature names in panel ", id, call. = FALSE)
    if (!all(vapply(raw[features], is.numeric, logical(1))))
      stop("Non-numeric features in panel ", id, call. = FALSE)
    rows <- match(as.character(person$person), key)
    list(features = features, values = raw[rows, features, drop = FALSE], keys = key)
  })
}

# The question as the model code sees it: the feature becomes an ordinary continuous variable (named after the
# feature) in a copy of the registry and the data frames, so model_support() and run_spec() are unchanged.
with_feature <- function(q, data, ref, feature, role) {
  registry <- data$registry
  p <- registry$panels[[ref$panel]]
  registry$sources[[ref$panel]] <- list(label = p$label, grain = "person", key = p$key)
  registry$variables[[feature]] <- list(
    label = paste(ref$panel, feature), roles = role, type = "continuous", contrast = p$contrast,
    derivation = list(source = ref$panel, kind = "numeric", column = feature))
  if (role == "outcome") registry$outcomes[[feature]] <- p$outcome
  values <- data$panels[[ref$panel]]$values[[feature]]
  data$person[[feature]] <- values
  if (role == "exposure") {
    for (y in names(data$longitudinal)) {
      frame <- data$longitudinal[[y]]
      frame[[feature]] <- values[match(frame$person, data$person$person)]
      data$longitudinal[[y]] <- frame
    }
  }
  data$registry <- registry
  q[[if (role == "exposure") "x" else "y"]] <- feature
  list(q = q, data = data)
}

panel_features <- function(q, data) {
  ref <- q$panel
  if (ref$scan) data$panels[[ref$panel]]$features else ref$feature
}

# One feature of a panel question: run_spec() (or model_support()) on the question as the model code sees it,
# with the rows labelled with the question's own x or y ("<panel>:<feature>").
feature_question <- function(canonical, data, rules, feature, mode = "run") {
  q <- canonical$spec
  role <- q$panel$role
  if (!feature %in% data$panels[[q$panel$panel]]$features)
    stop("Panel ", q$panel$panel, " has no feature ", feature, call. = FALSE)
  w <- with_feature(q, data, q$panel, feature, role)
  if (mode == "support") return(model_support(w$q, w$data))
  result <- run_spec(list(spec = w$q), w$data, rules)
  result$rows[[if (role == "exposure") "x" else "y"]] <- paste0(q$panel$panel, ":", feature)
  result$feature <- feature
  result
}

population_mask <- function(frame, filters) {
  keep <- rep(TRUE, nrow(frame))
  for (f in filters) {
    require_fields(frame, f$column, "person source")
    keep <- keep & frame[[f$column]] %in% unlist(f[["in"]], use.names = FALSE)
  }
  keep
}

level_index <- function(values, levels, field) {
  index <- match(as.character(values), levels)
  if (any(is.na(index) & !is.na(values))) stop("Unexpected level in ", field, call. = FALSE)
  index
}

derive_column <- function(d, values) {
  if (d$kind == "numeric") return(values)
  index <- level_index(values, d$levels, d$column)
  switch(d$kind,
    map = unname(d$map[d$levels[index]]),
    ordinal = ordered(index, levels = seq_along(d$levels), labels = d$levels),
    binary_levels = , factor = factor(index, levels = seq_along(d$levels), labels = d$levels))
}

visit_frame <- function(d, source, visits, predictors) {
  require_fields(visits, c(source$key, source$time, d$value, d$status), "visit source")
  key <- visits[[source$key]]
  year <- visits[[source$time]]
  # Stable time order preserves input order for tied visits. Baseline precedes
  # removal of visits with a missing measurement or diagnosis.
  dated <- order(year, na.last = NA, method = "radix")
  baseline <- dated[match(predictors$person, key[dated])]
  person <- match(key[dated], predictors$person)
  dated <- dated[!is.na(person)]
  person <- person[!is.na(person)]
  time <- year[dated] - year[baseline[person]]
  if (d$kind == "slope") {
    value <- visits[[d$value]][dated]
    observed <- !is.na(value)
    frame <- predictors[person[observed], , drop = FALSE]
    frame[[d$value]] <- value[observed]
    frame$time <- time[observed]
    return(frame)
  }
  status <- visits[[d$status]]
  level_index(status, d$levels, d$status)
  dx <- status[dated]
  at_risk <- status[baseline] %in% d$at_risk_at_baseline
  eligible <- at_risk[person] & !is.na(dx)
  if (d$require_followup) eligible <- eligible & time > 0
  later <- which(eligible)
  last <- later[!duplicated(person[later], fromLast = TRUE)]
  terminal <- later[dx[later] %in% c(d$event, d$censor)]
  first <- terminal[match(person[last], person[terminal])]
  endpoint <- ifelse(is.na(first), last, first)
  frame <- predictors[person[endpoint], , drop = FALSE]
  frame$time <- time[endpoint]
  frame$event <- as.integer(dx[endpoint] %in% d$event)
  frame
}

# source_paths: the file of each registry source, by source id. The server resolves them from site config; the
# registry names the sources but not where the files are. engine_hash identifies this engine (cli.R).
prepare_data <- function(registry, source_paths, engine_hash = NA_character_) {
  defs <- registry$sources
  missing <- setdiff(names(defs), names(source_paths))
  if (length(missing)) stop("No file given for source ", paste(missing, collapse = ", "), call. = FALSE)
  paths <- vapply(names(defs), function(id) source_paths[[id]], character(1))
  versions <- basename(paths)
  sources <- setNames(lapply(paths, function(p) as.data.frame(readRDS(p))), names(defs))
  ids <- source_ids(registry, sources)
  anchor <- names(Filter(function(s) s$grain == "person", defs))
  raw <- sources[[anchor]]
  key <- raw[[defs[[anchor]]$key]]
  if (anyNA(key) || anyDuplicated(key)) stop("Cross-sectional key must be unique and nonmissing")
  base <- population_mask(raw, registry$base_population$filter)
  person <- data.frame(person = key[base])
  populations <- lapply(registry$populations, function(pop) key[base & population_mask(raw, pop$filter)])
  filter_columns <- vapply(registry$base_population$filter, "[[", character(1), "column")
  for (id in names(registry$variables)) {
    d <- registry$variables[[id]]$derivation
    if (d$source != anchor) next
    require_fields(raw, d$column, anchor)
    values <- raw[[d$column]]
    # A base filter can deliberately exclude levels outside the analysis cohort.
    # Validate the other coded columns on the complete source as in the atlas.
    person[[id]] <- if (d$column %in% filter_columns) derive_column(d, values[base]) else
      derive_column(d, values)[base]
  }
  for (m in registry$modifiers) person[[m$column]] <- person[[m$variable]]
  predictors <- unique(c("person", variables_with_role(registry, "exposure"),
                         variables_with_role(registry, "covariate"),
                         vapply(registry$modifiers, "[[", character(1), "column")))
  frames <- list()
  for (y in names(registry$outcomes)) {
    d <- registry$variables[[y]]$derivation
    if (d$source != anchor)
      frames[[y]] <- visit_frame(d, defs[[d$source]], sources[[d$source]], person[predictors])
  }
  # Panels come after the sources in the data identity, so a registry without panels keeps its data hash.
  panel_paths <- character()
  panels <- list()
  if (length(registry$panels)) {
    missing <- setdiff(names(registry$panels), names(source_paths))
    if (length(missing)) stop("No file given for panel ", paste(missing, collapse = ", "), call. = FALSE)
    panel_paths <- vapply(names(registry$panels), function(id) source_paths[[id]], character(1))
    panels <- prepare_panels(registry, panel_paths, person, ids)
    ids <- unique(c(ids, unlist(lapply(panels, "[[", "keys"), use.names = FALSE)))
    paths <- c(paths, panel_paths)
    versions <- c(versions, basename(panel_paths))
  }
  labels <- sub("_([0-9]{4})([0-9]{2})([0-9]{2})\\.rds$", "_\\1-\\2-\\3.rds", unname(versions))
  inputs <- data.frame(file = labels, sha256 = unname(vapply(paths, file_sha256, character(1))))
  list(registry = registry, person = person, longitudinal = frames, populations = populations,
       panels = panels, inputs = inputs, ids = ids, data_version = paste(inputs$file, collapse = ";"),
       data_hash = paste(inputs$sha256, collapse = ";"), code_hash = engine_hash)
}

sort_json_keys <- function(x) {
  if (!is.list(x)) return(x)
  if (!is.null(names(x))) x <- x[order(names(x), method = "radix")]
  lapply(x, sort_json_keys)
}

canonical_spec <- function(spec, registry) {
  defaults <- list(s = "none", population = "all", covariates = "default", method = "default")
  if (!is.list(spec) || is.null(names(spec)) || anyDuplicated(names(spec)))
    stop("Expected a question object with distinct fields", call. = FALSE)
  unknown <- setdiff(names(spec), c("x", "y", names(defaults), "family"))
  if (length(unknown)) stop("Unknown field: ", paste(unknown, collapse = ", "), call. = FALSE)
  require_fields(spec, c("x", "y"), "question")
  if (!all(vapply(spec, is_string, logical(1)))) stop("Question values must be nonempty strings")
  spec <- c(spec, defaults[setdiff(names(defaults), names(spec))])
  check_role <- function(id, role) {
    if (!id %in% names(registry$variables)) stop("Unknown variable: ", id, call. = FALSE)
    if (!role %in% registry$variables[[id]]$roles) stop(id, " lacks the ", role, " role", call. = FALSE)
  }
  xref <- panel_ref(spec$x, registry)
  yref <- panel_ref(spec$y, registry)
  if (!is.null(xref) && !is.null(yref)) stop("Only one of x and y can be a panel feature", call. = FALSE)
  if (is.null(xref)) check_role(spec$x, "exposure")
  if (is.null(yref)) check_role(spec$y, "outcome")
  outcome <- if (is.null(yref)) registry$outcomes[[spec$y]] else registry$panels[[yref$panel]]$outcome
  if (!spec$covariates %in% names(outcome$covariate_sets)) stop("Unknown covariate set for ", spec$y)
  if (!spec$population %in% names(registry$populations)) stop("Unknown population")
  if (!spec$s %in% c("none", names(registry$modifiers))) stop("Unknown modifier")
  if (spec$method != "default") stop("Unknown method")
  modifier <- registry$modifiers[[spec$s]]
  reason <- modifier$not_applicable_with[[spec$x]]
  if (identical(modifier$variable, spec$x)) {
    reason <- modifier$not_applicable_reason
    if (is.null(reason)) reason <- paste(registry$variables[[spec$x]]$label, "is the exposure")
  }
  covars <- setdiff(outcome$covariate_sets[[spec$covariates]], c(spec$x, modifier$variable))
  resolved <- sort_json_keys(list(
    x = spec$x, y = spec$y, s = spec$s, population = spec$population,
    filter = registry$populations[[spec$population]]$filter, model = outcome$model,
    covariates = as.list(covars), reference = modifier$reference,
    applicable = is.null(reason), reason = reason))
  json <- jsonlite::toJSON(resolved, auto_unbox = TRUE)
  bytes <- charToRaw(enc2utf8(paste0(json, registry$registry_hash)))
  # Questions without a panel keep exactly the canonical form (and spec_id) they had before panels existed; the
  # panel part is derived from x or y, which the spec_id already covers.
  if (!is.null(xref) || !is.null(yref)) {
    ref <- if (is.null(xref)) yref else xref
    resolved$panel <- c(ref, list(role = if (is.null(xref)) "outcome" else "exposure"))
  }
  list(spec = resolved, spec_id = paste0(openssl::sha256(bytes)))
}

Surv <- survival::Surv

question_formula <- function(q, modifier, covars, response) {
  rhs <- c(if (q$s == "none") q$x else paste(q$x, "*", modifier$column), covars)
  switch(q$model,
    lmm_slope = reformulate(c(paste0("(", paste(rhs, collapse = " + "), ") * time"),
                              "(time | person)"), response = response),
    cox = reformulate(rhs, response = quote(Surv(time, event))),
    reformulate(rhs, response = q$y))
}

# Build the same complete cases and person-level denominators for both entry points.
model_support <- function(q, data) {
  registry <- data$registry
  x <- q$x
  y <- q$y
  xv <- registry$variables[[x]]
  yv <- registry$variables[[y]]
  modifier <- registry$modifiers[[q$s]]
  covars <- unlist(q$covariates, use.names = FALSE)
  label <- registry$populations[[q$population]]$label
  counts <- list(n = NA_integer_, n_obs = NA_integer_, n_events = NA_integer_,
                 x_levels = NULL, s_levels = NULL, xs_cells = NULL, events = NULL, ordinal_levels = NULL)
  d <- f <- NULL
  x_sd <- NA_real_
  if (q$applicable) {
    f <- question_formula(q, modifier, covars, yv$derivation$value)
    frame <- if (q$model %in% c("cox", "lmm_slope")) data$longitudinal[[y]] else data$person
    d <- frame[frame$person %in% data$populations[[q$population]], all.vars(f), drop = FALSE]
    # Binary level derivations are factors for adjustment and numeric for contrasts.
    if (xv$type == "binary" && is.factor(d[[x]])) d[[x]] <- as.integer(d[[x]]) - 1L
    if (yv$type == "binary" && is.factor(d[[y]])) d[[y]] <- as.integer(d[[y]]) - 1L
    d <- d[complete.cases(d), , drop = FALSE]
    for (field in covars) {
      if (isTRUE(registry$variables[[field]]$derivation$drop_if_single_level) &&
          length(unique(d[[field]])) == 1L) {
        covars <- setdiff(covars, field)
        f <- question_formula(q, modifier, covars, yv$derivation$value)
        label <- paste(unique(d[[field]]), "only")
      }
    }
    people <- if (q$model == "lmm_slope") d[!duplicated(d$person), , drop = FALSE] else d
    counts$n <- nrow(people)
    counts$n_obs <- nrow(d)
    if (yv$type == "binary") counts$n_events <- sum(d[[y]])
    if (q$model == "cox") counts$n_events <- sum(d$event)
    if (!is.na(counts$n_events))
      counts$events <- c(event = counts$n_events, non_event = counts$n - counts$n_events)
    if (yv$type == "ordinal") counts$ordinal_levels <- table(people[[y]])
    if (xv$type == "binary") {
      binary <- factor(people[[x]], levels = 0:1)
      counts$x_levels <- table(binary)
    } else x_sd <- sd(d[[x]])
    if (!is.null(modifier)) {
      strata <- people[[modifier$column]]
      if (!is.factor(strata)) strata <- factor(strata, levels = 0:1)
      counts$s_levels <- table(strata)
      if (xv$type == "binary") counts$xs_cells <- table(binary, strata)
    }
  }
  population <- sub("{label}", label, registry$population_template, fixed = TRUE)
  note <- registry$outcomes[[y]]$population_note
  if (!is.null(note)) population <- paste(population, note, sep = "; ")
  list(frame = d, formula = f, population = population, covars = covars, counts = counts, x_sd = x_sd)
}

support_counts <- function(canonical, data, rules) {
  model_support(canonical$spec, data)$counts
}

sufficiency <- function(counts, rules) {
  cell <- rules$min_cell
  if (counts$n < rules$min_n_model) return(paste("n <", rules$min_n_model))
  if (any(counts$x_levels < cell)) return(paste("X level has <", cell, "persons"))
  if (any(counts$events < cell)) return(paste("events or non-events <", cell))
  if (any(counts$ordinal_levels < rules$min_ordinal_level))
    return(paste("ordinal outcome level has <", rules$min_ordinal_level, "persons"))
  if (any(counts$xs_cells < cell)) return(paste("X by S cell has <", cell, "persons"))
  if (is.null(counts$x_levels) && any(counts$s_levels < cell)) return(paste("S level has <", cell, "persons"))
  NA_character_
}

fit_model <- function(model, f, d) {
  switch(model,
    ols = lm(f, data = d),
    ordinal_logistic = MASS::polr(f, data = d, Hess = TRUE),
    logistic = glm(f, data = d, family = binomial()),
    lmm_slope = lme4::lmer(f, data = d, REML = TRUE,
      control = lme4::lmerControl(optimizer = "bobyqa", optCtrl = list(maxfun = 1e5))),
    cox = survival::coxph(f, data = d, ties = "efron"))
}

estimate_rows <- function(rows, fit, x, modifier_term) {
  slope <- rows$model_type[1] == "lmm_slope"
  b <- if (slope) lme4::fixef(fit) else coef(fit)
  v <- as.matrix(vcov(fit))
  parts <- strsplit(names(b), ":", fixed = TRUE)
  coefficient <- function(vars) {
    matches <- vapply(parts, setequal, logical(1), vars)
    if (any(matches)) names(b)[which(matches)[1L]] else paste(vars, collapse = ":")
  }
  main <- coefficient(c(x, if (slope) "time"))
  interaction <- coefficient(c(x, modifier_term, if (slope) "time"))
  terms <- if (is.null(modifier_term)) list(main) else list(main, c(main, interaction), interaction)
  ols_fit <- rows$model_type[1] == "ols"
  critical <- if (ols_fit) qt(0.975, df.residual(fit)) else qnorm(0.975)
  for (i in seq_along(terms)) {
    k <- terms[[i]]
    if (anyNA(b[k])) {
      rows$status[i] <- "rank_deficient"
      rows$status_detail[i] <- paste("Missing or aliased coefficient:", paste(k[is.na(b[k])], collapse = ", "))
      next
    }
    effect <- sum(b[k])
    se <- sqrt(sum(v[k, k, drop = FALSE]))
    statistic <- abs(effect / se)
    p <- if (ols_fit) 2 * pt(-statistic, df.residual(fit)) else 2 * pnorm(-statistic)
    rows[i, c("effect", "se", "ci_low", "ci_high", "p", "direction")] <-
      list(effect, se, effect - critical * se, effect + critical * se, p, sign(effect))
  }
  rows
}

run_spec <- function(canonical, data, rules) {
  q <- canonical$spec
  x <- q$x
  y <- q$y
  registry <- data$registry
  xv <- registry$variables[[x]]
  yv <- registry$variables[[y]]
  outcome <- registry$outcomes[[y]]
  modifier <- registry$modifiers[[q$s]]
  pooled <- q$s == "none"
  model <- model_support(q, data)
  counts <- model$counts
  rows <- data.frame(
    x, x_source = registry$sources[[xv$derivation$source]]$label,
    x_type = xv$type, x_contrast = xv$contrast, y, y_type = yv$type,
    model_type = q$model, effect_scale = outcome$effect_scale, s = q$s,
    estimand = if (pooled) "pooled" else c("within_stratum", "within_stratum", "interaction"),
    stratum = if (pooled) NA_character_ else c(modifier$reference, modifier$other, modifier$interaction_label),
    covariates = paste(model$covars, collapse = ";"),
    formula = if (q$applicable) deparse1(model$formula) else NA_character_,
    population = model$population, n = counts$n, n_obs = counts$n_obs, n_events = counts$n_events,
    x_sd = model$x_sd, effect = NA_real_, se = NA_real_, ci_low = NA_real_, ci_high = NA_real_,
    p = NA_real_, direction = NA_integer_, status = "ok", status_detail = NA_character_,
    family = NA_character_, n_tests = NA_integer_, fdr = NA_real_,
    data_version = data$data_version, data_hash = data$data_hash,
    code_hash = data$code_hash, run_date = format_number(Sys.Date(), "date"))
  if (!q$applicable) {
    rows$status <- "not_applicable"
    rows$status_detail <- q$reason
    return(list(rows = rows, counts = counts))
  }
  reason <- sufficiency(counts, rules)
  if (!is.na(reason)) {
    rows$status <- "insufficient_data"
    rows$status_detail <- sanitize_text(reason, rules$message_length)
    return(list(rows = rows, counts = counts))
  }

  d <- model$frame
  if (q$model == "lmm_slope") {
    predictors <- c(x, model$covars)
    continuous <- Filter(function(id) registry$variables[[id]]$type == "continuous", predictors)
    for (field in continuous) d[[field]] <- d[[field]] - mean(d[[field]])
  }
  modifier_term <- modifier$column
  if (!pooled && is.factor(d[[modifier$column]]))
    modifier_term <- paste0(modifier$column, levels(d[[modifier$column]])[2L])
  warnings <- character()
  rows <- tryCatch(withCallingHandlers({
    fit <- if (q$model == "lmm_slope") withCallingHandlers(fit_model(q$model, model$formula, d),
      message = function(m) {
        warnings <<- c(warnings, conditionMessage(m))
        invokeRestart("muffleMessage")
      }) else fit_model(q$model, model$formula, d)
    if (q$model == "ordinal_logistic" && fit$convergence != 0L)
      warning("polr optimizer convergence code ", fit$convergence, call. = FALSE)
    estimate_rows(rows, fit, x, modifier_term)
  }, warning = function(w) {
    warnings <<- c(warnings, conditionMessage(w))
    invokeRestart("muffleWarning")
  }), error = function(e) {
    rows$status <- "fit_error"
    rows$status_detail <- conditionMessage(e)
    rows
  })
  rows$status_detail <- sanitize_text(rows$status_detail, rules$message_length)
  if (length(warnings)) {
    warnings <- sanitize_text(warnings, rules$message_length)
    rows$status_detail <- vapply(rows$status_detail, function(detail)
      paste(unique(na.omit(c(detail, warnings))), collapse = "; "), character(1), USE.NAMES = FALSE)
  }
  list(rows = rows, counts = counts)
}

# ---------------------------------------------------------------- descriptions
# describe_variable / describe_panel: aggregates of one registry variable, one panel feature or one panel, in
# one named population. Full precision here; the server rounds, suppresses small counts and top-codes ages.
QUANTILES <- c(p5 = .05, p25 = .25, p50 = .5, p75 = .75, p95 = .95)

check_description <- function(spec, registry) {
  if (!is.list(spec) || is.null(names(spec)) || anyDuplicated(names(spec)))
    stop("Expected a description request with distinct fields", call. = FALSE)
  unknown <- setdiff(names(spec), c("variable", "panel", "population"))
  if (length(unknown)) stop("Unknown field: ", paste(unknown, collapse = ", "), call. = FALSE)
  if (!all(vapply(spec, is_string, logical(1)))) stop("Values must be nonempty strings", call. = FALSE)
  if (is.null(spec$population)) spec$population <- "all"
  if (!spec$population %in% names(registry$populations)) stop("Unknown population", call. = FALSE)
  if (is.null(spec$variable) == is.null(spec$panel)) stop("Give a variable or a panel", call. = FALSE)
  if (!is.null(spec$panel)) {
    if (!spec$panel %in% names(registry$panels)) stop("Unknown panel: ", spec$panel, call. = FALSE)
    return(spec)
  }
  ref <- panel_ref(spec$variable, registry)
  if (!is.null(ref) && ref$scan) stop("Describe one feature, or the panel with describe_panel", call. = FALSE)
  if (is.null(ref) && !spec$variable %in% names(registry$variables))
    stop("Unknown variable: ", spec$variable, call. = FALSE)
  spec
}

continuous_summary <- function(v) {
  v <- v[!is.na(v)]
  if (!length(v)) return(list(n = 0L))
  c(list(n = length(v), mean = mean(v), sd = if (length(v) > 1L) sd(v) else NA_real_),
    as.list(setNames(unname(stats::quantile(v, QUANTILES, names = FALSE)), names(QUANTILES))))
}

describe_data <- function(spec, data) {
  registry <- data$registry
  keep <- data$person$person %in% data$populations[[spec$population]]
  out <- list(population = registry$populations[[spec$population]]$label, n_population = sum(keep))
  if (!is.null(spec$panel)) {
    p <- data$panels[[spec$panel]]
    values <- as.matrix(p$values[keep, , drop = FALSE])
    measured <- rowSums(!is.na(values)) > 0
    per_feature <- colSums(!is.na(values))
    m <- values[measured, , drop = FALSE]
    return(c(out, list(kind = "panel", n_features = ncol(values), n_measured = sum(measured),
                       people_per_feature = continuous_summary(per_feature),
                       missing_fraction = if (any(measured)) mean(is.na(m)) else NA_real_,
                       values = continuous_summary(as.vector(m)))))
  }
  ref <- panel_ref(spec$variable, registry)
  if (!is.null(ref)) {
    if (!ref$feature %in% data$panels[[ref$panel]]$features)
      stop("Panel ", ref$panel, " has no feature ", ref$feature, call. = FALSE)
    v <- data$panels[[ref$panel]]$values[[ref$feature]][keep]
    return(c(out, list(kind = "continuous", type = "continuous", n_missing = sum(is.na(v)),
                       values = continuous_summary(v))))
  }
  id <- spec$variable
  var <- registry$variables[[id]]
  d <- var$derivation
  if (d$kind %in% c("slope", "time_to_event")) {
    frame <- data$longitudinal[[id]]
    frame <- frame[frame$person %in% data$populations[[spec$population]], , drop = FALSE]
    if (d$kind == "slope") {
      frame <- frame[!is.na(frame[[d$value]]), , drop = FALSE]
      visits <- as.vector(table(frame$person))
      followup <- tapply(frame$time, frame$person, max)
      return(c(out, list(kind = "slope", type = var$type, n = length(visits), n_obs = nrow(frame),
                         n_two_or_more = sum(visits >= 2L), visits_per_person = continuous_summary(visits),
                         followup_years = continuous_summary(as.vector(followup)),
                         values = continuous_summary(frame[[d$value]]))))
    }
    return(c(out, list(kind = "time_to_event", type = var$type, n = nrow(frame), n_events = sum(frame$event),
                       followup_years = continuous_summary(frame$time))))
  }
  v <- data$person[[id]][keep]
  out <- c(out, list(type = var$type, n_missing = sum(is.na(v))))
  if (var$type == "continuous" || (is.numeric(v) && !var$type %in% c("binary", "ordinal", "categorical")))
    return(c(out, list(kind = "continuous", values = continuous_summary(as.numeric(v)))))
  counts <- if (is.factor(v)) table(v) else table(factor(v, levels = sort(unique(c(
    if (d$kind == "map") unname(na.omit(d$map)) else NULL, v[!is.na(v)])))))
  labels <- names(counts)
  if (d$kind == "map") {
    labels <- vapply(labels, function(value) paste(names(d$map)[!is.na(d$map) & d$map == as.integer(value)],
                                                   collapse = " / "), character(1))
    labels <- paste0(names(counts), " (", labels, ")")
  }
  c(out, list(kind = "levels", n = sum(!is.na(v)),
              levels = lapply(seq_along(counts), function(i) list(level = unname(labels[i]),
                                                                  n = as.integer(counts[[i]])))))
}
