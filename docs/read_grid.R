# Run from a directory containing an exported temperature_c.csv and grid_sidecar.json.
g <- as.matrix(read.csv("temperature_c.csv", header = FALSE, na.strings = "NaN",
                        dec = ".", colClasses = "numeric", check.names = FALSE))
dim(g)                         # native rows, columns
median(g, na.rm = TRUE)        # whole-frame median in degrees Celsius
# R matrix indices start at 1. Sensor pixel (x, y) is g[y + 1, x + 1].
