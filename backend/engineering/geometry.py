from __future__ import annotations

import math


def naca4_airfoil_points(
    code: str = "2412",
    chord: float = 300.0,
    num_points: int = 21,
    x_offset: float = 0.0,
    y_offset: float = 0.0,
    z_offset: float = 0.0,
    twist_deg: float = 0.0,
) -> list[tuple[float, float, float]]:
    """Generate ordered 3D perimeter points for a 4-digit NACA airfoil (upper TE -> LE -> lower TE).

    No duplicate point is emitted at LE or TE so CATIA HybridShapeSpline(closed=True) closes cleanly
    without degenerate zero-length segments.
    """
    clean = "".join(ch for ch in str(code) if ch.isdigit())
    if len(clean) != 4:
        raise ValueError(f"NACA code must be 4 digits, got: {code!r}")
    m = int(clean[0]) / 100.0
    p = int(clean[1]) / 10.0
    t = int(clean[2:]) / 100.0

    n_half = max(6, num_points // 2)
    # Cosine spacing from 0 (LE) to 1 (TE)
    betas = [math.pi * i / n_half for i in range(n_half + 1)]
    xs = [0.5 * (1.0 - math.cos(b)) for b in betas]

    upper: list[tuple[float, float]] = []
    lower: list[tuple[float, float]] = []

    for idx, x in enumerate(xs):
        yt = (
            5.0
            * t
            * (
                0.2969 * math.sqrt(max(x, 0.0))
                - 0.1260 * x
                - 0.3516 * x**2
                + 0.2843 * x**3
                - 0.1015 * x**4
            )
        )
        if m == 0.0 or p == 0.0:
            yc = 0.0
            dyc_dx = 0.0
        elif x < p:
            yc = (m / (p**2)) * (2.0 * p * x - x**2)
            dyc_dx = (2.0 * m / (p**2)) * (p - x)
        else:
            yc = (m / ((1.0 - p) ** 2)) * ((1.0 - 2.0 * p) + 2.0 * p * x - x**2)
            dyc_dx = (2.0 * m / ((1.0 - p) ** 2)) * (p - x)

        theta = math.atan(dyc_dx)
        xu = (x - yt * math.sin(theta)) * chord
        yu = (yc + yt * math.cos(theta)) * chord
        xl = (x + yt * math.sin(theta)) * chord
        yl = (yc - yt * math.cos(theta)) * chord

        if idx == 0:
            # Single LE point (x=0, y=0)
            upper.append((0.0, 0.0))
        else:
            upper.append((xu, yu))
            lower.append((xl, yl))

    # Perimeter: upper TE -> ... -> LE -> ... -> lower TE
    loop_2d = list(reversed(upper)) + lower

    rad = math.radians(twist_deg)
    cos_t = math.cos(rad)
    sin_t = math.sin(rad)
    cx = 0.25 * chord  # quarter-chord twist center

    pts_3d: list[tuple[float, float, float]] = []
    for px, py in loop_2d:
        dx = px - cx
        dy = py
        rx = cx + dx * cos_t - dy * sin_t + x_offset
        ry = dx * sin_t + dy * cos_t + y_offset
        pts_3d.append((round(rx, 4), round(ry, 4), round(z_offset, 4)))
    return pts_3d


def circle_3d_points(
    radius: float,
    z_offset: float = 0.0,
    x_offset: float = 0.0,
    y_offset: float = 0.0,
    num_points: int = 16,
) -> list[tuple[float, float, float]]:
    n = max(8, num_points)
    pts: list[tuple[float, float, float]] = []
    for i in range(n):
        ang = 2.0 * math.pi * i / n
        pts.append(
            (
                round(x_offset + radius * math.cos(ang), 4),
                round(y_offset + radius * math.sin(ang), 4),
                round(z_offset, 4),
            )
        )
    return pts


def ellipse_3d_points(
    rx: float,
    ry: float,
    z_offset: float = 0.0,
    x_offset: float = 0.0,
    y_offset: float = 0.0,
    num_points: int = 20,
) -> list[tuple[float, float, float]]:
    n = max(8, num_points)
    pts: list[tuple[float, float, float]] = []
    for i in range(n):
        ang = 2.0 * math.pi * i / n
        pts.append(
            (
                round(x_offset + rx * math.cos(ang), 4),
                round(y_offset + ry * math.sin(ang), 4),
                round(z_offset, 4),
            )
        )
    return pts
