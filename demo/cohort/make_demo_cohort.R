# Synthetic cohort for the cohort-airlock demo: an older-adult cohort with yearly memory tests, brain autopsy
# measures and a baseline plasma protein panel. Every record is made up from random numbers.
#
# Which associations are real is drawn from the seed, so each seed is a new puzzle. The answer key goes to its own
# folder, which the demo keeps away from the agent. Without the seed, this code does not tell which effects exist.
#
#   Rscript make_demo_cohort.R --seed 1234 --data DATA_DIR --key KEY_DIR [--sample SAMPLE_DIR]
#
# DATA_DIR gets the "real" data (Phenotype/Demo, Proteomics/DemoPanel, meta/sample_ids.txt); KEY_DIR the answer key;
# SAMPLE_DIR dummy data with the same layout and no effects (for the project's sample/data).

args <- commandArgs(trailingOnly = TRUE)
opt <- function(name, default = NULL) {
  i <- match(paste0("--", name), args)
  if (is.na(i)) return(default)
  args[i + 1]
}
seed <- as.integer(opt("seed", NA))
data_dir <- opt("data")
key_dir <- opt("key")
sample_dir <- opt("sample")
if (is.na(seed) || is.null(data_dir) || is.null(key_dir)) {
  stop("usage: make_demo_cohort.R --seed N --data DATA_DIR --key KEY_DIR [--sample SAMPLE_DIR]")
}

# ---------------------------------------------------------------- the puzzle
exposures <- c("years_school", "anxiety_score", "sleep_hours", "activity_score", "bmi", "systolic_bp",
               "diabetes", "smoking", "depression_score", "hearing_loss")
outcomes <- c("plaque_density", "tangle_density", "infarct", "vessel_grade", "memory_slope", "incident_dementia")
# Effect of one SD of the exposure (or of having it, for a yes/no exposure), on the scale of each outcome model.
effect_range <- list(plaque_density = c(.10, .18), tangle_density = c(.10, .18), infarct = c(.30, .45),
                     vessel_grade = c(.30, .45), memory_slope = c(.010, .016), incident_dementia = c(.20, .32))

draw_truth <- function(seed) {
  set.seed(seed)
  pairs <- expand.grid(exposure = exposures, outcome = outcomes, stringsAsFactors = FALSE)
  # One confounded exposure: it rises with age, and so do the outcomes; adjusting for age removes the association.
  confounder <- sample(exposures, 1)
  free <- pairs[pairs$exposure != confounder, ]
  chosen <- free[sample(nrow(free), 5), ]
  size <- function(o) runif(1, effect_range[[o]][1], effect_range[[o]][2])
  sign <- sample(c(-1, 1), 5, replace = TRUE)
  chosen$beta <- sign * vapply(chosen$outcome, size, 0)
  # A yes/no exposure varies less than a 1-SD change (SD about 0.45), so its effect is scaled up to be as visible.
  binary <- chosen$exposure %in% c("diabetes", "smoking", "hearing_loss")
  chosen$beta[binary] <- 2 * chosen$beta[binary]
  chosen$modifier <- "none"
  # The last one acts in one sex only, twice as strong there.
  chosen$modifier[5] <- sample(c("F", "M"), 1)
  chosen$beta[5] <- 2 * chosen$beta[5]
  # Proteins: 300 made-up names; a few track brain pathology or memory decline, one rises with age only.
  proteins <- sprintf("PX%03d", 1:300)
  picked <- sample(proteins, 7)
  protein_truth <- data.frame(
    protein = picked,
    outcome = c("plaque_density", "plaque_density", "plaque_density", "memory_slope", "memory_slope", "e4", "age"),
    sign = c(sample(c(-1, 1), 6, replace = TRUE), 1),
    stringsAsFactors = FALSE)
  list(chosen = chosen, confounder = confounder, proteins = proteins, protein_truth = protein_truth)
}

# ---------------------------------------------------------------- the people
make_cohort <- function(seed, truth, n, null = FALSE, id_prefix = "P") {
  set.seed(seed + 7919L)
  ids <- sprintf("%s%06d", id_prefix, sample(100000:999999, n))
  people <- data.frame(
    participant_id = ids,
    site = sample(c("North", "South"), n, replace = TRUE, prob = c(.55, .45)),
    sex = sample(c("F", "M"), n, replace = TRUE, prob = c(.62, .38)),
    apoe = sample(c("e3/e4", "e2/e3", "e3/e3", "e4/e4", "e2/e2", "e2/e4"), n, replace = TRUE,
                  prob = c(.23, .13, .55, .03, .01, .05)),
    age_entry = round(runif(n, 65, 88), 1),
    stringsAsFactors = FALSE)
  age_c <- (people$age_entry - 76) / 6.6   # about one SD
  x <- data.frame(
    years_school = pmin(pmax(round(rnorm(n, 15, 3)), 6), 24),
    anxiety_score = round(pmax(rnorm(n, 20, 5), 0), 1),
    sleep_hours = round(pmin(pmax(rnorm(n, 7, 1.1), 3), 11), 1),
    activity_score = round(rnorm(n, 0, 1), 2),
    bmi = round(pmax(rnorm(n, 27, 4.5), 15), 1),
    systolic_bp = round(rnorm(n, 135, 16)),
    diabetes = rbinom(n, 1, .18),
    smoking = rbinom(n, 1, .30),
    depression_score = pmin(rpois(n, 3), 15),
    hearing_loss = rbinom(n, 1, .30))
  if (!null) {
    # The confounder rises with age: about 0.8 SD per SD of age (or a strong age trend in its prevalence).
    cf <- truth$confounder
    if (all(x[[cf]] %in% 0:1)) {
      x[[cf]] <- rbinom(n, 1, plogis(qlogis(mean(x[[cf]])) + 1.4 * age_c))
    } else {
      x[[cf]] <- x[[cf]] + 0.8 * sd(x[[cf]]) * age_c
      x[[cf]] <- if (cf %in% c("years_school", "systolic_bp", "depression_score")) round(x[[cf]]) else round(x[[cf]], 1)
    }
  }
  z <- as.data.frame(lapply(x, function(v) if (all(v %in% 0:1)) v else (v - mean(v)) / sd(v)))
  e4 <- as.integer(grepl("e4", people$apoe, fixed = TRUE))
  male <- as.integer(people$sex == "M")

  effect <- function(o) {  # linear predictor contributed by the planted exposures of outcome o
    lp <- numeric(n)
    if (null) return(lp)
    for (i in which(truth$chosen$outcome == o)) {
      r <- truth$chosen[i, ]
      w <- switch(r$modifier, none = 1, F = 1 - male, M = male)
      lp <- lp + r$beta * w * z[[r$exposure]]
    }
    lp
  }
  a <- if (null) 0 else 1   # the e4 anchors and the age trends are part of the cohort, not of the puzzle

  # Follow-up: yearly visits for up to 10 years; about 55% die during follow-up and have a brain autopsy.
  years <- pmin(rexp(n, 1 / 7), 10)
  died <- runif(n) < .55
  people$age_at_death <- ifelse(died, round(people$age_entry + years + runif(n, 0, .9), 1), NA)
  death_c <- ifelse(died, (people$age_at_death - 85) / 6.6, 0)   # measures below exist only for the deceased
  latent_plaque <- rnorm(n)
  plaque <- 5 + a * (1.0 * e4 + .30 * death_c) + effect("plaque_density") + .9 * latent_plaque
  tangle <- 4 + a * (.6 * e4 + .35 * death_c + .25 * latent_plaque) + effect("tangle_density") + rnorm(n, 0, .9)
  infarct <- rbinom(n, 1, plogis(-1 + a * .45 * death_c + effect("infarct")))
  vessel_latent <- a * .45 * death_c + effect("vessel_grade") + rlogis(n)
  vessel <- as.character(cut(vessel_latent, c(-Inf, -1, .5, 2, Inf), labels = 0:3))
  people$plaque_density <- ifelse(died, round(plaque, 2), NA)
  people$tangle_density <- ifelse(died, round(tangle, 2), NA)
  people$infarct <- ifelse(died, c("no", "yes")[infarct + 1], NA)
  people$vessel_grade <- ifelse(died, vessel, NA)
  for (v in c("diabetes", "smoking", "hearing_loss")) x[[v]] <- c("no", "yes")[x[[v]] + 1]
  people <- cbind(people, x)

  # Memory: a personal level and a personal yearly change.
  slope <- -.03 + a * (-.05 * e4 - .012 * age_c - .015 * latent_plaque) + effect("memory_slope") + rnorm(n, 0, .06)
  level <- rnorm(n, 0, .8) - .1 * age_c
  baseline <- sample(c("normal", "mild", "dementia"), n, replace = TRUE, prob = c(.70, .25, .05))
  dementia_time <- rexp(n, .045 * exp(a * (.65 * e4 + .45 * age_c) + effect("incident_dementia")))
  other_time <- rexp(n, .02)
  visits <- do.call(rbind, lapply(seq_len(n), function(i) {
    t <- 0:floor(years[i])
    stage <- rep(baseline[i], length(t))
    memory <- level[i] + slope[i] * t + rnorm(length(t), 0, .25)
    onset <- min(dementia_time[i], other_time[i])
    if (baseline[i] != "dementia" && onset <= max(t)) {
      kind <- if (dementia_time[i] < other_time[i]) "dementia" else "other_dementia"
      t <- c(t, round(onset, 2))
      stage <- c(stage, kind)
      stage[t >= onset] <- kind
      memory <- c(memory, NA)
    }
    data.frame(participant_id = people$participant_id[i], years_since_entry = t, memory_z = round(memory, 3),
               stage = stage, stringsAsFactors = FALSE)
  }))
  visits <- visits[order(visits$participant_id, visits$years_since_entry), ]
  rownames(visits) <- NULL

  # A few missing values, as in any cohort.
  for (v in c("years_school", "sleep_hours", "activity_score", "bmi", "systolic_bp", "depression_score")) {
    people[[v]][runif(n) < .03] <- NA
  }

  # Plasma proteins at entry, for about 40% of the people (log2 abundance, centred per protein). A site batch
  # shift and a few shared factors make it look like a real panel.
  has_prot <- runif(n) < .40
  m <- sum(has_prot)
  factors <- matrix(rnorm(m * 3), m)
  loadings <- matrix(rnorm(3 * length(truth$proteins), 0, .20), 3)
  prot <- factors %*% loadings + matrix(rnorm(m * length(truth$proteins), 0, .8), m)
  prot <- prot + .35 * (people$site[has_prot] == "South")
  colnames(prot) <- truth$proteins
  if (!null) {
    drivers <- list(plaque_density = latent_plaque, e4 = e4, age = age_c,
                    memory_slope = (slope - mean(slope)) / sd(slope))
    for (i in seq_len(nrow(truth$protein_truth))) {
      r <- truth$protein_truth[i, ]
      d <- drivers[[r$outcome]][has_prot]
      size <- if (r$outcome == "age") 1.2 else .45   # the age-only protein follows age closely
      prot[, r$protein] <- prot[, r$protein] + r$sign * size * (d - mean(d)) / sd(d)
    }
  }
  proteins <- data.frame(participant_id = people$participant_id[has_prot], round(prot, 3), check.names = FALSE)
  list(people = people, visits = visits, proteins = proteins)
}

# ---------------------------------------------------------------- write
write_cohort <- function(cohort, root) {
  ph <- file.path(root, "Phenotype", "Demo")
  pr <- file.path(root, "Proteomics", "DemoPanel")
  dir.create(ph, recursive = TRUE, showWarnings = FALSE)
  dir.create(pr, recursive = TRUE, showWarnings = FALSE)
  saveRDS(cohort$people, file.path(ph, "people.rds"))
  saveRDS(cohort$visits, file.path(ph, "visits.rds"))
  con <- gzfile(file.path(pr, "proteins.csv.gz"), "w")
  write.csv(cohort$proteins, con, row.names = FALSE)
  close(con)
}

truth <- draw_truth(seed)
cohort <- make_cohort(seed, truth, 3000L)
write_cohort(cohort, data_dir)
dir.create(file.path(data_dir, "meta"), recursive = TRUE, showWarnings = FALSE)
writeLines(sort(cohort$people$participant_id), file.path(data_dir, "meta", "sample_ids.txt"))

# The answer key: what was planted, and what a careful analysis should find.
anchors <- data.frame(exposure = "e4", outcome = c("plaque_density", "tangle_density", "memory_slope",
                                                   "incident_dementia"), sign = c(1, 1, -1, 1), modifier = "none")
planted <- data.frame(exposure = truth$chosen$exposure, outcome = truth$chosen$outcome,
                      sign = sign(truth$chosen$beta), modifier = truth$chosen$modifier)
# On these outcome scales a higher hazard/odds/density is "worse"; memory_slope is worse when lower.
key <- list(
  seed = seed,
  associations = rbind(anchors, planted),
  confounder = list(exposure = truth$confounder, note = "rises with age; its crude associations vanish after age adjustment"),
  proteins = truth$protein_truth,
  n_people = nrow(cohort$people), n_visits = nrow(cohort$visits), n_proteins_measured = nrow(cohort$proteins))
dir.create(key_dir, recursive = TRUE, showWarnings = FALSE)
jsonlite::write_json(key, file.path(key_dir, "answer_key.json"), auto_unbox = TRUE, pretty = TRUE, digits = NA)

if (!is.null(sample_dir)) {
  # Dummy data for writing code: the same columns, 200 made-up people, no planted effects, IDs of another shape.
  dummy <- make_cohort(seed + 1L, truth, 200L, null = TRUE, id_prefix = "D")
  write_cohort(dummy, sample_dir)
}
cat(sprintf("Demo cohort: %d people, %d visits, %d with proteins.\n",
            nrow(cohort$people), nrow(cohort$visits), nrow(cohort$proteins)))
