# Synthetic toy cohort for airlock-questions tests and the demo. All records are synthetic: random numbers from
# a fixed seed, with planted effects (APOE e4 on plaque density, memory slope and incident dementia; anxiety on
# plaque density). Its column names and codings differ from any real cohort on purpose.
#   Rscript make_toy_cohort.R tests/questions/toy
set.seed(20261125)
n <- 400L
followup <- 6L
people <- data.frame(
  pid = sprintf("T%04d", seq_len(n)),
  site = sample(rep(c("North", "South"), each = n / 2)),
  sex_code = sample(c("F", "M"), n, replace = TRUE),
  apoe = sample(c("e3/e4", "e2/e3", "e3/e3", "e4/e4", "e2/e2", "e2/e4"),
                n, replace = TRUE, prob = c(.25, .16, .48, .04, .02, .05)),
  years_school = sample(8:20, n, replace = TRUE),
  anxiety_score = rnorm(n, 20, 5),
  age_entry = runif(n, 65, 85)
)
e4 <- grepl("e4", people$apoe, fixed = TRUE)
people$age_at_death <- people$age_entry + followup + runif(n, 0, 5)
people$plaque_density <- 5 + 1.5 * e4 + 0.10 * people$anxiety_score + rnorm(n)
people$infarct <- sample(c("no", "yes"), n, replace = TRUE, prob = c(.7, .3))
people$vessel_grade <- sample(as.character(0:3), n, replace = TRUE)

# Incident dementia has twice the instantaneous rate in carriers. The competing
# diagnosis is independent. Baseline dementia excludes a person from the risk set.
baseline <- sample(c("normal", "mild", "dementia"), n, replace = TRUE, prob = c(.68, .27, .05))
dementia_time <- rexp(n, rate = .08 * 2^e4)
other_time <- rexp(n, rate = .04)
terminal_time <- pmin(dementia_time, other_time)
terminal_stage <- ifelse(dementia_time < other_time, "dementia", "other_dementia")
intercept <- rnorm(n, 0, .8)
slope <- -.03 - .05 * e4 + rnorm(n, 0, .07)

visits <- do.call(rbind, lapply(seq_len(n), function(i) {
  time <- 0:followup
  # Annual memory assessments continue after diagnosis. Record the exact first
  # diagnosis in an additional visit with no scheduled memory assessment.
  stage <- rep(baseline[i], length(time))
  memory <- intercept[i] + slope[i] * time + rnorm(length(time), 0, .25)
  if (baseline[i] != "dementia" && terminal_time[i] <= followup) {
    time <- c(time, terminal_time[i])
    stage <- c(stage, terminal_stage[i])
    stage[time >= terminal_time[i]] <- terminal_stage[i]
    memory <- c(memory, NA_real_)
  }
  data.frame(pid = people$pid[i], years_since_entry = time, memory_z = memory, stage = stage)
}))
visits <- visits[order(visits$pid, visits$years_since_entry), ]
rownames(visits) <- NULL

args <- commandArgs(trailingOnly = TRUE)
destination <- if (length(args)) args[1] else "."
dir.create(destination, recursive = TRUE, showWarnings = FALSE)
saveRDS(people, file.path(destination, "people.rds"))
saveRDS(visits, file.path(destination, "visits.rds"))
cat(sprintf("Wrote %d people and %d visits to %s.\n", nrow(people), nrow(visits), destination))
