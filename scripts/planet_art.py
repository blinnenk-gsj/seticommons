"""Original illustration for the SETI Commons preview. Run with numpy, scipy and Pillow."""

from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import map_coordinates

ROOT = Path(__file__).resolve().parents[1]
SCALE = 2
W, H = 1200 * SCALE, 630 * SCALE


def render():
    rng = np.random.default_rng(1960)
    y, x = np.mgrid[:H, :W].astype(np.float32) / SCALE

    def fractal(u, v, size, octaves, persistence=0.59):
        result = np.zeros_like(u)
        amplitude = 1.0
        for _ in range(octaves):
            tile = rng.standard_normal((512, 512), dtype=np.float32)
            result += amplitude * map_coordinates(tile, (v / size, u / size), order=1, mode="grid-wrap")
            size /= 2.07
            amplitude *= persistence
            u, v = 0.8 * u - 0.6 * v, 0.6 * u + 0.8 * v
        return result

    def rgb(r, g, b):
        return np.array([r, g, b], dtype=np.float32)

    def light(a, color):
        return a[..., None] * color

    def fade(d, width):
        return np.exp(-np.abs(d) / width)

    # Diffuse, filamentary dust and individual stars.
    warp = fractal(x, y, 132, 7)
    mist = fractal(x + 30 * warp, y, 92, 9, 0.72)
    band = fade(x + 0.82 * y - 1030 - 32 * warp, 155)
    dust = np.exp(np.clip(0.58 * mist + 0.18 * warp, -4, 2.3)) * band
    scene = rgb(6, 8, 16) + light(dust, rgb(18, 6, 11)) + light(band, rgb(26, 4, 9))
    scene += light(fade(x - 505, 380) * fade(y - 175, 275), rgb(7, 9, 17))
    for i in range(5800):
        a, b = rng.integers(W), rng.integers(H)
        f = rng.random() ** 6
        glow = 0.3 + 0.72 * f
        if i < 40:
            glow *= 1.5
        k = int(glow * 7)
        sl = np.s_[max(0, b - k) : b + k + 1, max(0, a - k) : a + k + 1]
        d2 = ((x[sl] * SCALE - a) ** 2 + (y[sl] * SCALE - b) ** 2) / glow**2
        power = (17 + 310 * f) * (0.38 + 0.7 * min(1, a / (850 * SCALE)))
        scene[sl] += light(
            (np.exp(-0.65 * d2) + 0.074 * np.exp(-0.074 * d2)) * power,
            rgb(1, 0.86, 0.74) if i % 3 else rgb(0.72, 0.83, 1),
        )

    # Tangent sunlight, with the illuminated limb curling towards the viewer.
    cx, cy, radius = 1188, 482, 473
    dx, dy = x - cx, y - cy
    r = np.hypot(dx, dy)
    h = radius - r
    theta = np.arctan2(-dy, -dx)
    angle = 0.696
    arc = (theta - angle) * radius
    strength = 0.14 + 0.86 * fade(arc, 320)
    # Curved surface coordinates compress terrain towards the limb.
    depth = np.sqrt(np.maximum(0, radius**2 - r**2))
    u = theta * radius
    v = radius * np.arccos(np.minimum(1, r / radius))
    a = fractal(u, v, 100, 8, 0.58)
    b = fractal(u + 18 * a, v - 9 * a, 55, 9, 0.66)
    c = fractal(u + 23 * b + 21 * a, v - 13 * a, 31, 8, 0.65)
    continents = np.clip(0.3 + 0.39 * a + 0.16 * b, 0, 1)
    cloud = np.clip(0.18 + 0.18 * b + 0.11 * c + 0.15 * a, 0, 1) ** 1.6
    ridges = np.abs(fractal(u + 8 * a, v + 4 * b, 22, 7, 0.63))
    terrain = 0.19 + 0.5 * continents + 0.26 * ridges + 0.12 * c + 0.13 * b
    texture = np.maximum(0.08, terrain + 1.35 * cloud)
    incidence = ((-dx * np.cos(angle) - dy * np.sin(angle)) * 0.49 - depth * 0.872) / radius
    sun = np.maximum(0, incidence)
    albedo = texture * sun**0.68 * strength
    planet = rgb(5, 6, 12) + light(texture * fade(h, 190), rgb(12, 8, 12))
    planet += light(albedo, rgb(328, 88, 61)) + light(cloud * albedo, rgb(112, 68, 58))
    planet += light(fade(h, 43) * strength, rgb(87, 12, 13))
    scene = np.where((h > 0)[..., None], planet, scene)
    # Scattering in the outer atmosphere and the narrow white-hot rim.
    for width, color in [
        (94, (56, 2, 6)),
        (31, (125, 6, 8)),
        (9, (171, 28, 12)),
        (3, (245, 99, 48)),
        (1, (318, 275, 212)),
    ]:
        scene += light(strength * fade(h, width), rgb(*color))

    # A small crescent in the same stellar light.
    px, py = x - 639, y - 113
    pr = np.hypot(px, py)
    pz = np.sqrt(np.maximum(0, 25**2 - pr**2))
    phase = np.maximum(0, (0.73 * px + 0.27 * py - 0.63 * pz) / 25)
    moon = rgb(10, 9, 16) + light(phase**0.7 * (1 + 0.14 * mist), rgb(225, 109, 81))
    scene = np.where((pr <= 25)[..., None], moon, scene)
    scene += light(fade(pr - 25, 1.2) * phase, rgb(183, 78, 55))

    # Solar disk crossing the limb. A subtle horizontal diffraction streak.
    sx = dx + (radius + 1) * np.cos(angle)
    sy = dy + (radius + 1) * np.sin(angle)
    dist = np.hypot(sx, sy)
    for width, color in [
        (154, (126, 8, 11)),
        (58, (215, 38, 11)),
        (23, (290, 148, 55)),
        (9, (600, 543, 452)),
    ]:
        scene += light(fade(dist, width), rgb(*color))
    scene += light(fade(sy, 1.15) * fade(sx, 128), rgb(175, 74, 57))
    scene += light(fade(sy, 5.2) * fade(sx, 150), rgb(44, 9, 8))
    scene += rng.normal(0, 1.65, (H, W, 1)).astype(np.float32)
    return Image.fromarray(np.clip(scene, 0, 255).astype("uint8"))


if __name__ == "__main__":
    render().save(ROOT / "docs/brand/planet-limb.jpg", quality=94, subsampling=0, optimize=True)
