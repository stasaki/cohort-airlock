# Product of two linear coefficients with the Sobel approximation.
fit_method <- function(x, y, covariates, mediator, options) {
  z <- as.matrix(covariates)
  first <- lm(mediator ~ x + z)
  second <- lm(y ~ x + mediator + z)
  if (df.residual(second) <= 0) return(list(status = "insufficient"))
  if (second$rank < length(coef(second))) return(list(status = "rank_deficient"))
  a <- unname(summary(first)$coefficients["x", ])
  b <- unname(summary(second)$coefficients["mediator", ])
  effect <- a[1] * b[1]
  se <- sqrt((b[1] * a[2])^2 + (a[1] * b[2])^2)
  if (!is.finite(se) || se <= 0) return(list(status = "insufficient"))
  list(effect = effect, se = se, statistic = effect / se, p = 2 * pnorm(-abs(effect / se)))
}
