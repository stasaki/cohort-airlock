# The R half of the release check, and the text helpers the engine uses. The server (Python, airlock_core)
# formats and sanitises the released rows again with the same rules (tests/test_core_analysis.py checks that
# both write the same text), and makes the release decision.

# The values of every source's key column: the cohort's own identifiers, used only inside this process to scan
# the rows (scan_ids) and never returned.
source_ids <- function(registry, sources) {
  ids <- Map(function(source, frame) {
    if (!source$key %in% names(frame)) stop("Missing source key column", call. = FALSE)
    as.character(frame[[source$key]])
  }, registry$sources, sources[names(registry$sources)])
  unique(unlist(ids, use.names = FALSE))
}

# Hit counts of the source keys in the rows: a cell that is a key value, has one as a token, contains one, or
# contains a key column name. Only the counts leave this process.
scan_ids <- function(rows, ids, keys) {
  ids <- ids[!is.na(ids) & nzchar(ids)]
  hits <- c(n_exact = 0L, n_token = 0L, n_substring = 0L, n_name = 0L)
  for (column in names(rows)) {
    cells <- rows[[column]]
    cells <- as.character(cells[!is.na(cells)])
    if (!length(cells)) next
    tokens <- strsplit(cells, "[[:space:][:punct:]]+")
    hits[["n_exact"]] <- hits[["n_exact"]] + sum(cells %in% ids)
    hits[["n_token"]] <- hits[["n_token"]] + sum(vapply(tokens, function(t) any(t %in% ids), logical(1)))
    substring <- logical(length(cells))
    for (id in ids) substring <- substring | grepl(id, cells, fixed = TRUE)
    hits[["n_substring"]] <- hits[["n_substring"]] + sum(substring)
    name <- logical(length(cells))
    for (key in keys) name <- name | grepl(key, cells, fixed = TRUE)
    hits[["n_name"]] <- hits[["n_name"]] + sum(name)
  }
  as.list(hits)
}

# scan_ids() for many row sets at once (the features of a panel scan): the same counts for each set, with one pass
# over the IDs for all cells instead of one per set.
scan_ids_parts <- function(parts, ids, keys) {
  ids <- ids[!is.na(ids) & nzchar(ids)]
  per_part <- lapply(parts, function(rows) unlist(lapply(rows, function(values)
    as.character(values[!is.na(values)])), use.names = FALSE))
  cells <- as.character(unlist(per_part, use.names = FALSE))
  part <- rep(seq_along(parts), lengths(per_part))
  tokens <- strsplit(cells, "[[:space:][:punct:]]+")
  substring <- logical(length(cells))
  for (id in ids) substring <- substring | grepl(id, cells, fixed = TRUE)
  name <- logical(length(cells))
  for (key in keys) name <- name | grepl(key, cells, fixed = TRUE)
  flags <- list(n_exact = cells %in% ids,
                n_token = vapply(tokens, function(t) any(t %in% ids), logical(1)),
                n_substring = substring, n_name = name)
  counts <- lapply(flags, function(f) tabulate(part[f], nbins = length(parts)))
  lapply(seq_along(parts), function(i) lapply(counts, function(n) n[[i]]))
}

sanitize_text <- function(text, max_length = 160L) {
  text <- gsub("\\p{Nd}", "#", text, perl = TRUE)
  text <- gsub("[`'\"\\p{Pi}\\p{Pf}]", "", text, perl = TRUE)
  substr(trimws(gsub("[[:space:]]+", " ", text)), 1L, max_length)
}

format_number <- function(value, kind) {
  if (kind == "date") return(format(as.Date(value), "%Y-%m-%d"))
  pattern <- switch(kind, count = "%.0f", estimate = "%.5e", stop("Unknown number format"))
  text <- sprintf(pattern, value)
  text[is.na(value)] <- NA_character_
  text
}

file_sha256 <- function(path) {
  con <- file(path, "rb")
  on.exit(close(con))
  paste0(openssl::sha256(con))
}
