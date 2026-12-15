# Partial F test for nonlinearity. df is the numerator degrees of freedom.
fit_method <- function(x, y, covariates, options) {
  if (length(unique(x)) <= options$df) return(list(status = "insufficient"))
  z <- as.matrix(covariates)
  linear <- lm(y ~ x + z)
  spline <- lm(y ~ splines::ns(x, df = options$df) + z)
  if (df.residual(spline) <= 0) return(list(status = "insufficient"))
  if (spline$rank < length(coef(spline))) return(list(status = "rank_deficient"))
  comparison <- anova(linear, spline)
  list(statistic = comparison[["F"]][2], df = comparison[["Df"]][2], p = comparison[["Pr(>F)"]][2])
}
