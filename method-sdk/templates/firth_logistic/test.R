d <- synthetic_inputs()
d$y <- as.integer(d$x > 0)  # complete separation
fit <- run_method(d)
stopifnot(is.finite(fit$effect), fit$effect > 0)
d$y[] <- 1
stopifnot(run_method(d)$status == "insufficient")
