# Figure 6.2: Reported build and validation effort in the OVG application set.
#
# Publication adaptation. The original script contained the reported hours. This
# version reads them from a CSV file. It has not been executed, because R was not
# available when the change was made.
#
# Usage:
#   Rscript Figure_6_2_OVG_Reported_Effort.R reported_effort.csv
#
# The input is a CSV file with one row for each study database and the columns
# study, database_type, build_hours and validation_hours. database_type is
# either "Clinical" or "Diary". The reported values are not distributed.
#
# Outputs are saved to "Figure_6_2_output" under the working directory.
# Uses base R only. No additional packages are required.

args <- commandArgs(trailingOnly = TRUE)
if (length(args) != 1L) {
  stop("Usage: Rscript Figure_6_2_OVG_Reported_Effort.R <reported effort CSV>")
}

output_dir <- file.path(getwd(), "Figure_6_2_output")
if (!dir.exists(output_dir) && !dir.create(output_dir, recursive = TRUE)) {
  stop("Cannot create output directory: ", output_dir)
}

# Values are decimal hours, not clock times. Where a study has no separate diary
# database, omit the row. Do not enter zero.
dat <- read.csv(args[1], stringsAsFactors = FALSE)
required <- c("study", "database_type", "build_hours", "validation_hours")
missing_columns <- setdiff(required, names(dat))
if (length(missing_columns) > 0L) {
  stop("The input has no column: ", paste(missing_columns, collapse = ", "))
}

stopifnot(
  nrow(dat) > 0L,
  all(dat$database_type %in% c("Clinical", "Diary")),
  !anyDuplicated(paste(dat$study, dat$database_type)),
  all(is.finite(dat$build_hours)),
  all(is.finite(dat$validation_hours)),
  all(dat$build_hours >= 0),
  all(dat$validation_hours >= 0)
)

# Clinical databases are drawn above diary databases, in the order supplied.
# Horizontal space reflects hours on one common, linear scale.
dat <- rbind(dat[dat$database_type == "Clinical", ],
             dat[dat$database_type == "Diary", ])
n_clinical <- sum(dat$database_type == "Clinical")
n_diary <- sum(dat$database_type == "Diary")
dat$plot_y <- c(if (n_clinical > 0L) n_diary + 2L + rev(seq_len(n_clinical)),
                if (n_diary > 0L) rev(seq_len(n_diary)))
y_top <- n_clinical + n_diary + 2
x_top <- max(100, 20 * ceiling(max(dat$build_hours, dat$validation_hours) / 20))

make_figure <- function() {
  old <- par(no.readonly = TRUE)
  on.exit(par(old), add = TRUE)
  par(mai = c(0.68125, 1.598, 0.5995, 0.1836), family = "sans", cex = 1,
      mgp = c(2.1, 0.65, 0), las = 1, xaxs = "i", yaxs = "i")

  plot.new()
  plot.window(xlim = c(0, x_top + 3), ylim = c(0.3, y_top + 1.7))

  # Light dotted guides are guides only, not differences or confidence limits.
  for (tick in seq(0, x_top, by = 20)) {
    segments(tick, 0.5, tick, y_top + 0.45, lty = 3, lwd = 0.35)
  }
  axis(1, at = seq(0, x_top, by = 20), tck = -0.012,
       lwd = 0.7, lwd.ticks = 0.7, cex.axis = 0.93)
  axis(2, at = dat$plot_y, labels = dat$study, tick = FALSE,
       line = 0.1, cex.axis = 0.92)
  mtext("Reported effort (hours)", side = 1, line = 2.25, cex = 1.0)

  # Group labels are distinct from the legend and study labels.
  header_x <- grconvertX(0.015, from = "ndc", to = "user")
  text(header_x, y_top + 1.15, sprintf("Clinical databases (n = %d)", n_clinical), adj = 0,
       xpd = NA, font = 2, cex = 1.02)
  text(header_x, n_diary + 1.15, sprintf("Diary databases (n = %d)", n_diary), adj = 0,
       xpd = NA, font = 2, cex = 1.02)

  # Default monochrome points: filled circles for build, open circles
  # for validation. No connecting line: these are separate activities,
  # not before/after measurements or additive portions of a total.
  points(dat$build_hours, dat$plot_y, pch = 16, cex = 1.03)
  points(dat$validation_hours, dat$plot_y, pch = 1, cex = 1.08, lwd = 1.1)
  text(dat$build_hours + 1.8, dat$plot_y,
       labels = sprintf("%.1f", dat$build_hours), adj = 0, cex = 0.89)
  text(dat$validation_hours + 1.8, dat$plot_y,
       labels = sprintf("%.1f", dat$validation_hours), adj = 0, cex = 0.89)

  legend(x_top + 3, grconvertY(0.985, from = "ndc", to = "user"),
         legend = c("Build", "Validation"),
         pch = c(16, 1), pt.cex = 1.03, pt.lwd = 1.1,
         horiz = TRUE, xjust = 1, bty = "n", xpd = NA,
         cex = 0.95, x.intersp = 0.65, y.intersp = 1)
}

# Page dimensions: 17.3 x 13.8 cm (resize proportionally to your text width).
width_in <- 6.8
height_in <- 5.45
stem <- file.path(output_dir, "Figure_6_2_OVG_Reported_Effort")

save_one <- function(open_device) {
  open_device()
  on.exit(dev.off(), add = TRUE)
  make_figure()
}

save_one(function() {
  pdf(paste0(stem, ".pdf"), width = width_in, height = height_in,
      family = "Helvetica", pointsize = 10, useDingbats = FALSE,
      title = "Reported OVG database build and validation effort")
})

# Headless PNG/SVG generation uses Cairo where available.
if (capabilities("cairo")) {
  save_one(function() {
    svg(paste0(stem, ".svg"), width = width_in, height = height_in,
        pointsize = 10, family = "sans")
  })
  save_one(function() {
    png(paste0(stem, ".png"), width = width_in, height = height_in,
        units = "in", res = 600, pointsize = 10, type = "cairo")
  })
} else {
  warning("PDF saved. SVG/PNG skipped because this R build lacks Cairo support.")
}

write.csv(dat[c("study", "database_type", "build_hours", "validation_hours")],
          file.path(output_dir, "Figure_6_2_Source_Data.csv"), row.names = FALSE)
writeLines(capture.output(sessionInfo()), file.path(output_dir, "R_session_info.txt"))
message("Figure files saved in: ", normalizePath(output_dir))
