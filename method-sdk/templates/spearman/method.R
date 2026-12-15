fit_method <- function(x, y, options) {
  if (length(x) < 3L || !var(x) || !var(y)) return(list(status = "insufficient"))
  fit <- cor.test(x, y, method = "spearman", exact = FALSE, alternative = options$alternative)
  list(effect = unname(fit$estimate), statistic = unname(fit$statistic), p = fit$p.value)
}
