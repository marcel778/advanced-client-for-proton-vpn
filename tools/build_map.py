# SPDX-FileCopyrightText: 2026 marcel778 and contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""
Builds tunnel/assets/world.json from a Natural Earth TopoJSON file
(world-atlas, countries-50m.json).

The countries are projected with Web-Mercator into a 1000 units wide plane,
simplified, and written as SVG path strings keyed by ISO 3166 alpha-2 code.

Usage: python3 -I tools/build_map.py <countries-50m.json> <out.json>
       python3 -I tools/build_map.py --fix <world.json>   (repair rings across 180°)
"""
import json
import math
import sys

WIDTH = 1000.0
TOP_LAT = 84.0
BOTTOM_LAT = -58.0
MIN_DIST = 0.22  # simplification threshold in map units


def merc_y(lat):
    lat = max(min(lat, 89.0), -89.0)
    return WIDTH / (2 * math.pi) * math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


Y_TOP = merc_y(TOP_LAT)
HEIGHT = Y_TOP - merc_y(BOTTOM_LAT)


def project(lon, lat):
    return (lon + 180.0) / 360.0 * WIDTH, Y_TOP - merc_y(lat)


def decode_arcs(topo):
    sx, sy = topo["transform"]["scale"]
    tx, ty = topo["transform"]["translate"]
    arcs = []
    for arc in topo["arcs"]:
        x = y = 0
        pts = []
        for dx, dy in arc:
            x += dx
            y += dy
            pts.append((x * sx + tx, y * sy + ty))
        arcs.append(pts)
    return arcs


def ring_points(ring, arcs):
    pts = []
    for idx in ring:
        arc = arcs[idx] if idx >= 0 else list(reversed(arcs[~idx]))
        pts.extend(arc if not pts else arc[1:])
    return pts


def simplify(pts):
    out = [pts[0]]
    for p in pts[1:]:
        q = out[-1]
        if abs(p[0] - q[0]) + abs(p[1] - q[1]) >= MIN_DIST:
            out.append(p)
    return out


def _clip(pts, keep):
    """Sutherland-Hodgman against one vertical line: keep(x) -> (inside?, line x)."""
    out = []
    for i, cur in enumerate(pts):
        prev = pts[i - 1]
        cur_in, x0 = keep(cur[0])
        prev_in, _ = keep(prev[0])
        if cur_in != prev_in and cur[0] != prev[0]:
            t = (x0 - prev[0]) / (cur[0] - prev[0])
            out.append((x0, prev[1] + t * (cur[1] - prev[1])))
        if cur_in:
            out.append(cur)
    return out


def split_antimeridian(pts, width=WIDTH):
    """A ring that crosses 180° (Chukotka, Fiji) jumps from one map edge to the
    other; filled as it is, it paints a band across the whole world. The ring
    is unwrapped into one piece and cut at the map edges into the parts that
    lie left and right."""
    jumps = any(abs(b[0] - a[0]) > width / 2 for a, b in zip(pts, pts[1:] + pts[:1]))
    if not jumps:
        return [pts]
    unwrapped, shift = [pts[0]], 0.0
    for a, b in zip(pts, pts[1:]):
        dx = b[0] - a[0]
        if dx > width / 2:
            shift -= width
        elif dx < -width / 2:
            shift += width
        unwrapped.append((b[0] + shift, b[1]))
    parts = []
    for offset in (-width, 0.0, width):
        moved = [(x + offset, y) for x, y in unwrapped]
        piece = _clip(_clip(moved, lambda x: (x >= 0, 0.0)), lambda x: (x <= width, width))
        if len(piece) >= 3 and max(x for x, _ in piece) - min(x for x, _ in piece) > 0.05:
            parts.append(piece)
    return parts


def _path(pts):
    head = f"M{pts[0][0]:.1f} {pts[0][1]:.1f}"
    body = "".join(f"L{x:.1f} {y:.1f}" for x, y in pts[1:])
    return head + body + "Z"


def ring_to_path(ring_lonlat):
    projected = [project(lon, lat) for lon, lat in ring_lonlat if lat > BOTTOM_LAT - 1]
    if len(projected) < 3:
        return ""
    out = ""
    for part in split_antimeridian(projected):
        pts = simplify(part)
        if len(pts) >= 3:
            out += _path(pts)
    return out


def fix_existing(path):
    """Repairs the rings that cross 180° in an already built world.json."""
    import re
    with open(path, encoding="utf-8") as f:
        world = json.load(f)
    width = world["width"]
    fixed = []
    for code, svg in world["countries"].items():
        rings = re.findall(r"M[^MZ]*Z?", svg)
        out = ""
        for ring in rings:
            nums = [float(v) for v in re.findall(r"-?\d+(?:\.\d+)?", ring)]
            pts = list(zip(nums[0::2], nums[1::2]))
            parts = split_antimeridian(pts, width)
            if parts != [pts]:
                fixed.append(code)
            out += "".join(_path(p) for p in parts) if parts != [pts] else ring
        world["countries"][code] = out
    with open(path, "w", encoding="utf-8") as f:
        json.dump(world, f, separators=(",", ":"))
    print("fixed:", ", ".join(sorted(set(fixed))) or "nothing")


def main(src, dst):
    with open(src, encoding="utf-8") as f:
        topo = json.load(f)
    with open("/usr/share/iso-codes/json/iso_3166-1.json", encoding="utf-8") as f:
        iso = json.load(f)["3166-1"]
    numeric_to_a2 = {c["numeric"]: c["alpha_2"] for c in iso}
    name_fallback = {"Kosovo": "XK", "N. Cyprus": "CY", "Somaliland": "SO"}

    arcs = decode_arcs(topo)
    countries = {}
    for geo in topo["objects"]["countries"]["geometries"]:
        code = numeric_to_a2.get(geo.get("id")) or name_fallback.get(geo["properties"]["name"])
        if not code or code == "AQ":
            continue
        polys = geo["arcs"] if geo["type"] == "MultiPolygon" else [geo["arcs"]]
        parts = []
        for poly in polys:
            for ring in poly:
                p = ring_to_path(ring_points(ring, arcs))
                if p:
                    parts.append(p)
        if parts:
            countries[code] = countries.get(code, "") + "".join(parts)

    out = {
        "width": WIDTH, "height": round(HEIGHT, 2),
        "topLat": TOP_LAT, "bottomLat": BOTTOM_LAT,
        "source": "Natural Earth 1:50m (public domain), converted by world-atlas (ISC, Michael Bostock)",
        "countries": countries,
    }
    with open(dst, "w", encoding="utf-8") as f:
        json.dump(out, f, separators=(",", ":"))
    print(f"{len(countries)} countries, {sum(len(v) for v in countries.values())} chars")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--fix":
        fix_existing(sys.argv[2])
    else:
        main(sys.argv[1], sys.argv[2])
