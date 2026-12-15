# Writes the synthetic omics fixtures in this folder with stOmics::save_omics_rds().
#
# Regeneration requires SummarizedExperiment, GenomicRanges and stOmics 0.1.0 with source.sha256 support.
# The checked-in fixtures let the tests run without these R packages.
# Run from this folder, in UTC so the sidecars carry no local time zone:
#   TZ=UTC Rscript make_fixtures.R
# All values are random numbers from a fixed seed; the IDs are in tests/data/dummy_sample_ids.txt.

suppressMessages({
  library(SummarizedExperiment)
  library(GenomicRanges)
})
stopifnot(Sys.getenv("TZ") == "UTC")

# dummy_expr: RangedSummarizedExperiment, 30 features x 12 samples from 10 individuals
# (GTX-0010 has three samples), one missing value, scalar and non-scalar metadata.
set.seed(20261126)
genes <- sprintf("ENSG%011d", 1:30)
samples <- sprintf("GTX-%04d_dlpfc", 1:12)
m <- matrix(as.numeric(rpois(30 * 12, 40)), 30, 12, dimnames = list(genes, samples))
m[5, 3] <- NA
rr <- GRanges(sample(c("chr1", "chr2", "chr3"), 30, replace = TRUE),
              IRanges(start = (1:30) * 1000, width = 500),
              strand = sample(c("+", "-"), 30, replace = TRUE))
names(rr) <- genes
mcols(rr) <- DataFrame(feature_id = genes, symbol = paste0("GENE", 1:30), geneid = 1:30)
cd <- DataFrame(
  sample_id = samples,
  individual_id = sprintf("GTX-%04d", c(1:10, 10, 10)),
  batch = rep(c("b1", "b2", "b3"), 4),
  msex = rep(0:1, 6),
  age_death = c(81, 95, 77, 90, 88, 99, 84, 86, 79, 92, 92, 92),
  row.names = samples
)
meta <- list(
  dataset_id = "dummy_bulkrnaseq_dlpfc",
  label = "Dummy RNA-seq",
  description = "Synthetic data for cohort-airlock tests",
  version = "1.0",
  platform = "Bulk RNA Sequencing (Bulk RNA-seq)",
  type = "transcriptomics",
  tissue = "DLPFC",
  sample_type = "postmortem",
  genome = "hg38",
  feature_id_type = "Ensembl",
  data_type = "counts",
  batch_var = "batch",
  excluded = "GTX-0011_dlpfc",
  cluster_assignments = data.frame(a = 1:3)
)
se <- SummarizedExperiment(assays = list(data = m), rowRanges = rr, colData = cd, metadata = meta)
stOmics::save_omics_rds(se, "dummy_expr.rds")

# plain_se: a plain SummarizedExperiment (no ranges), gene symbols as row names (so the strict
# check does not pass with gene IDs), one assay not called "data", no individual_id, no metadata
# (the writer then gives empty metadata.fields and metadata.other).
set.seed(20261127)
ids <- sprintf("GTX-%04d", 21:26)
counts <- matrix(rpois(8 * 6, 15), 8, 6, dimnames = list(paste0("GENE_", LETTERS[1:8]), ids))
se <- SummarizedExperiment(assays = list(counts = counts),
                           colData = DataFrame(batch = rep(c("b1", "b2"), 3), row.names = ids))
stOmics::save_omics_rds(se, "plain_se.rds")

# all_missing: every assay value missing, so the writer gives only a missing rate and
# NA in the QC tables; metadata with numeric and logical scalars, a missing scalar and a vector.
ids <- sprintf("GTX-%04d", 31:34)
m <- matrix(NA_real_, 5, 4, dimnames = list(sprintf("ENSG%011d", 101:105), ids))
se <- SummarizedExperiment(assays = list(data = m),
                           colData = DataFrame(individual_id = ids, row.names = ids),
                           metadata = list(dataset_id = "dummy_all_missing", n_batches = 2L, scale = 0.25,
                                           normalized = FALSE, qc_version = NA, thresholds = c(0.1, 0.5, 0.9)))
stOmics::save_omics_rds(se, "all_missing.rds")
