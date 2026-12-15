# Robust M-estimation, with the standard error reported by summary.rlm.
fit_method <- function(x, y, covariates, options) {
  design <- cbind(1, x, as.matrix(covariates))
  if (nrow(design) <= ncol(design)) return(list(status = "insufficient"))
  if (qr(design)$rank < ncol(design)) return(list(status = "rank_deficient"))
  psi <- switch(options$psi, huber = MASS::psi.huber, bisquare = MASS::psi.bisquare)
  fit <- MASS::rlm(design, y, psi = psi, maxit = 100)
  if (!fit$converged) return(list(status = "nonconverged"))
  b <- unname(summary(fit)$coefficients[2, ])
  list(effect = b[1], se = b[2], statistic = b[3])
}
