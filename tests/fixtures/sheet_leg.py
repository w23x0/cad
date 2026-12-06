"""A valid pin plus a zero-thickness sheet "leg" (the cotter-pin failure mode)."""

from build123d import Box, Compound, Face, Location

pin = Box(4, 4, 20)
leg = Face.make_rect(4, 10).moved(Location((0, 6, -5)))

result = Compound([pin, leg])
