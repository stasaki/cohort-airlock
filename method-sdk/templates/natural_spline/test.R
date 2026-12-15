d <- synthetic_inputs()
d$y <- d$y + d$x^2
fit <- run_method(d, list(df = 4))
stopifnot(fit$df == 3, fit$p < 0.001)
