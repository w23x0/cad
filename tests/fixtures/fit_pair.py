"""Two-part fit with clearance: a 30 x 20 x 1.6 board in a 31 x 21 tray pocket.

0.5 mm side clearance, 0.2 mm above the pocket floor; bounding boxes overlap,
so the pairwise boolean really runs and must return 0 mm3.
"""

from build123d import Box, Location

tray = Box(40, 30, 4) - Box(31, 21, 2).moved(Location((0, 0, 1)))  # pocket z 0..2
board = Box(30, 20, 1.6).moved(Location((0, 0, 0.2 + 0.8)))

result = [tray, board]
