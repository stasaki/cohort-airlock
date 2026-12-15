d <- list(x = 1:6, y = c(5, 4, 4, 2, 3, 1))
fit <- run_method(d)
stopifnot(all.equal(fit$effect, cor(rank(d$x), rank(d$y))),
          run_method(d, list(alternative = "less"))$p < fit$p,
          run_method(list(x = 1:6, y = rep(0, 6)))$status == "insufficient")
