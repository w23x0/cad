"""Deliberately interfering assembly: the pin overlaps the block by 1 mm."""

from build123d import Box, Location

block = Box(10, 10, 10)
pin = Box(4, 4, 6).moved(Location((0, 0, 5 + 3 - 1)))  # bottom face 1 mm inside block

result = [block, pin]
