# Dummy phenotype .rds files for tests/test_rds.py. Run from this folder: Rscript make_fixtures.R
# IDs are the made-up GTX-00NN IDs from ../dummy_sample_ids.txt. Values are random.
set.seed(1)
n <- 40
ids <- sprintf("GTX-%04d", 1:n)
pheno <- data.frame(
  projid    = ids,
  study     = factor(rep(c("ROS", "MAP"), length.out = n)),
  age_death = round(runif(n, 70, 100), 1),
  msex      = rep(0:1, length.out = n),
  braaksc   = sample(0:6, n, replace = TRUE),
  dx        = factor(c(rep("NCI", 20), rep("AD", 17), rep("FTD", 3))),   # FTD: fewer than 5
  ad        = rep(c(TRUE, FALSE, NA, TRUE), length.out = n),
  stringsAsFactors = FALSE
)
saveRDS(pheno, "pheno.rds")

by_rowname <- pheno[, -1]                  # IDs as row names only
rownames(by_rowname) <- ids
saveRDS(by_rowname, "pheno_rownames.rds")

saveRDS(list(a = 1, b = "x"), "a_list.rds") # not a table

with_list <- pheno                          # a list column: pyreadr (librdata) cannot read this
with_list$visits <- I(lapply(seq_len(n), function(i) seq_len(i %% 3 + 1)))
saveRDS(with_list, "pheno_listcol.rds")
