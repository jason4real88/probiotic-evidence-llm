#!/usr/bin/env Rscript
# Pool the AI-extracted outcome data and compare with the Cochrane review's pooled results.
#
# Usage: Rscript analysis/meta_analysis.R [results_dir] [gold_dir]
#   reads  <results_dir>/effect_binary.csv, effect_continuous.csv  (from `probevid export`)
#          <gold_dir>/pooled_targets.csv                           (from `probevid gold`)
#   writes <results_dir>/meta_analysis.csv and forest plots.
#
# RevMan's "M-H, Random" and "IV, Random" analyses both use the DerSimonian-Laird
# between-study variance, so method = "DL" is the like-for-like comparison; REML is
# reported as a sensitivity analysis.

suppressPackageStartupMessages(library(metafor))

args <- commandArgs(trailingOnly = TRUE)
results_dir <- if (length(args) >= 1) args[1] else "results"
gold_dir <- if (length(args) >= 2) args[2] else "data/gold"

targets <- read.csv(file.path(gold_dir, "pooled_targets.csv"), stringsAsFactors = FALSE)
cochrane <- function(id) targets[targets$analysis == id, ][1, ]

read_effects <- function(name) {
  path <- file.path(results_dir, name)
  if (!file.exists(path) || length(readLines(path, warn = FALSE)) < 2) return(NULL)
  read.csv(path, stringsAsFactors = FALSE)
}

summarise_fit <- function(fit, outcome, subset, k_participants, target, back = identity) {
  data.frame(
    outcome = outcome, subset = subset, method = fit$method,
    k = fit$k, participants = k_participants,
    estimate = back(as.numeric(fit$b)), ci_low = back(fit$ci.lb), ci_high = back(fit$ci.ub),
    i2 = round(fit$I2, 1), tau2 = signif(fit$tau2, 3),
    cochrane_k = target$n_studies, cochrane_participants = target$n_participants,
    cochrane_estimate = target$estimate, cochrane_ci_low = target$ci_low, cochrane_ci_high = target$ci_high
  )
}

save_forest <- function(fit, path, ...) {
  png(path, width = 9, height = 1.6 + 0.22 * fit$k, units = "in", res = 200)
  par(mar = c(4, 1, 1, 1))
  forest(fit, refline = 0, header = "Study", cex = 0.75, ...)
  invisible(dev.off())
}

rows <- list()
bin <- read_effects("effect_binary.csv")
if (!is.null(bin)) {
  bin$verified <- as.logical(bin$verified)
  target <- cochrane("1.1")
  for (subset in c("verified", "all")) {
    d <- if (subset == "verified") bin[bin$verified, ] else bin
    if (nrow(d) < 2) next
    es <- escalc(measure = "RR", ai = ev_pro, n1i = n_pro, ci = ev_ctl, n2i = n_ctl, data = d,
                 drop00 = TRUE, slab = study_id)
    for (m in c("DL", "REML")) {
      fit <- rma(yi, vi, data = es, method = m)
      rows[[length(rows) + 1]] <- summarise_fit(fit, "diarrhoea_48h_RR", subset,
                                                sum(d$n_pro + d$n_ctl), target, back = exp)
    }
    if (subset == "verified") {
      save_forest(rma(yi, vi, data = es, method = "DL"), file.path(results_dir, "forest_rr.png"),
                  atransf = exp, xlab = "Risk ratio, diarrhoea lasting 48 h or more (probiotic vs control)")
    }
  }
}

cont <- read_effects("effect_continuous.csv")
if (!is.null(cont)) {
  cont$verified <- as.logical(cont$verified)
  cont$approximated <- as.logical(cont$approximated)
  target <- cochrane("1.2")
  subsets <- list(verified = cont$verified & !cont$approximated,
                  verified_incl_approx = cont$verified,
                  all = rep(TRUE, nrow(cont)))
  for (subset in names(subsets)) {
    d <- cont[subsets[[subset]], ]
    if (nrow(d) < 2) next
    es <- escalc(measure = "MD", m1i = m_pro, sd1i = sd_pro, n1i = n_pro,
                 m2i = m_ctl, sd2i = sd_ctl, n2i = n_ctl, data = d, slab = study_id)
    for (m in c("DL", "REML")) {
      fit <- rma(yi, vi, data = es, method = m)
      rows[[length(rows) + 1]] <- summarise_fit(fit, "duration_hours_MD", subset,
                                                sum(d$n_pro + d$n_ctl), target)
    }
    if (subset == "verified") {
      save_forest(rma(yi, vi, data = es, method = "DL"), file.path(results_dir, "forest_md.png"),
                  xlab = "Mean difference in duration of diarrhoea, hours (probiotic - control)")
    }
  }
}

if (length(rows) == 0) {
  message("No study-level effects to pool yet. Run `probevid run extract` and `probevid export` first.")
  quit(status = 0)
}
out <- do.call(rbind, rows)
num <- vapply(out, is.numeric, logical(1))
out[num] <- lapply(out[num], function(x) round(x, 3))
write.csv(out, file.path(results_dir, "meta_analysis.csv"), row.names = FALSE)
print(out[, c("outcome", "subset", "method", "k", "estimate", "ci_low", "ci_high", "i2",
              "cochrane_k", "cochrane_estimate", "cochrane_ci_low", "cochrane_ci_high")], row.names = FALSE)
