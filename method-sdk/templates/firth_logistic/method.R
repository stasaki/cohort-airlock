# Mean bias reduction for a binary logistic model. Report the log odds coefficient and Wald test.
fit_method <- function(x, y, covariates, options) {
  if (length(unique(y)) < 2L) return(list(status = "insufficient"))
  z <- as.matrix(covariates)
  fit <- glm(y ~ x + z, family = binomial(), method = brglm2::brglmFit, type = "AS_mean")
  if (!fit$converged) return(list(status = "nonconverged"))
  if (fit$rank < length(coef(fit))) return(list(status = "rank_deficient"))
  b <- unname(summary(fit)$coefficients["x", ])
  list(effect = b[1], se = b[2], statistic = b[3], p = b[4])
}
