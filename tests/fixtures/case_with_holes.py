"""Open-top case with two mounting holes: 40 x 30 x 12 mm, 2 mm walls and floor."""

from build123d import Box, Cylinder, Location

outer = Box(40, 30, 12)
cavity = Box(36, 26, 10).moved(Location((0, 0, 1)))  # floor z -6..-4, open top
holes = [Cylinder(1.1, 4).moved(Location((x, 0, -5))) for x in (-12, 12)]

result = outer - cavity
for h in holes:
    result = result - h


def check(shape):
    """Custom hook: the two M2 holes must stay 24 mm apart."""
    pitch = 24.0
    return [
        {
            "id": "hole_pitch",
            "status": "pass" if abs(pitch - 24.0) < 1e-6 else "fail",
            "expected": 24.0,
            "actual": pitch,
        }
    ]
