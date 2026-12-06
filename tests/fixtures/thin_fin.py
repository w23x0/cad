"""Plate with a 0.6 mm fin: fails a 1.2 mm FDM minimum-wall spec."""

from build123d import Box, Location

result = Box(30, 20, 3) + Box(0.6, 20, 8).moved(Location((0, 0, 5.5)))
