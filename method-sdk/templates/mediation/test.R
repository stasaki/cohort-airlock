d <- synthetic_inputs(n = 5000L)
fit <- run_method(d)
stopifnot(abs(fit$effect - 0.6 * 0.7) < 0.05)
d$mediator <- d$x
stopifnot(run_method(d)$status == "rank_deficient")
