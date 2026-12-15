d <- synthetic_inputs()
d$y[1] <- 1000
fit <- run_method(d)
ols <- lm(d$y ~ d$x + d$covariates$z)
stopifnot(abs(fit$effect - 0.5) < abs(coef(ols)[2] - 0.5))
d$covariates$z <- d$x
stopifnot(run_method(d)$status == "rank_deficient")
