# Independent R reference for the bundled 80 x 60 synthetic scene only.
# Usage: Rscript verify_synthetic.R <reviewed raw2temp.R> <new output CSV>
args <- commandArgs(trailingOnly = TRUE)
stopifnot(length(args) == 2L, file.exists(args[1]), !file.exists(args[2]))
source(args[1], local = TRUE)
# The synthetic camera stores most coefficients in little-endian IEEE binary32.
f32 <- function(x) {
  readBin(writeBin(as.double(x), raw(), size = 4L, endian = "little"),
          "double", n = length(x), size = 4L, endian = "little")
}
counts <- outer(0:59, 0:79, function(y, x) {
  14300 + 4*x + 7*y + (x*y) %% 97 + 1300*(x > 44 & y < 25)
})
grid <- raw2temp(counts, E = f32(.94), OD = f32(1.75),
                 RTemp = f32(290.15) - 273.15, ATemp = f32(294.15) - 273.15,
                 IRWTemp = f32(291.15) - 273.15, IRT = f32(1), RH = 100*f32(.48),
                 PR1 = f32(15000), PB = f32(1400), PF = f32(1), PO = -6200,
                 PR2 = f32(.014), ATA1 = f32(.0065), ATA2 = f32(.0126),
                 ATB1 = f32(-.0022), ATB2 = f32(-.0066), ATX = f32(1.9))
stopifnot(identical(dim(grid), c(60L, 80L)), all(is.finite(grid)))
writeLines(apply(grid, 1, function(row) paste(sprintf("%.17g", row), collapse = ",")),
           args[2], useBytes = TRUE)
