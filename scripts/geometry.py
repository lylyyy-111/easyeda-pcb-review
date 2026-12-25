"""EasyEDA Pro V4 routing geometry checks, v0.2. Read-only, coordinates in mil."""
import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
from width_steps import boards, copper_lines


def analyze_geometry(pcb, net, short_mil):
    title, layers, vias, lines, skipped = copper_lines(pcb, net)
    groups = defaultdict(list)
    for name, layer, a, b, width, uid in lines:
        groups[name, layer, min(a, b), max(a, b), width].append(uid)

    hits = []
    ends = defaultdict(list)
    for (name, layer, a, b, width), ids in groups.items():
        ids.sort()
        if len(ids) > 1:
            hits.append(dict(rule="duplicate", net=name, layer_id=layer, layer=layers[layer],
                             start=a, end=b, width=width, ids=ids))
        # Count one physical direction for an exact duplicate group.
        for point, other in ((a, b), (b, a)):
            ends[name, layer, point].append((other, width, ids[0]))

    shorts = {}
    for (name, layer, p), arms in ends.items():
        if len(arms) != 2 or (name, *p) in vias:
            continue
        (a, w1, i), (b, w2, j) = arms
        ux, uy = a[0] - p[0], a[1] - p[1]
        vx, vy = b[0] - p[0], b[1] - p[1]
        angle = math.degrees(math.atan2(abs(ux * vy - uy * vx), ux * vx + uy * vy))
        context = dict(net=name, layer_id=layer, layer=layers[layer])
        if 1e-7 < angle < 90 - 1e-7:
            hits.append(dict(**context, rule="acute", point=p, angle_deg=round(angle, 7),
                             ids=sorted([i, j])))
        elif angle >= 180 - 1e-7 and w1 == w2:
            for other, uid, neighbor in ((a, i, j), (b, j, i)):
                length = math.dist(p, other)
                if length > short_mil or (name, *other) in vias:
                    continue
                if len(ends[name, layer, other]) > 2:
                    continue
                row = shorts.setdefault(uid, dict(**context, rule="short_collinear",
                    start=min(p, other), end=max(p, other), width=w1, length=round(length, 6),
                    id=uid, neighbors=[]))
                row["neighbors"].append(neighbor)
    hits.extend(shorts.values())
    hits.sort(key=lambda h: (h["rule"], h["net"], h["layer_id"], h.get("point", h.get("start"))))
    counts = Counter(h["rule"] for h in hits)
    return dict(board=title, checked=len(lines), skipped=skipped, count=len(hits),
                counts={k: counts[k] for k in ("acute", "short_collinear", "duplicate")}, hits=hits)


def review_geometry(path, net=None, short_mil=2.0):
    if not math.isfinite(short_mil) or short_mil <= 0:
        raise ValueError("short_mil must be finite and positive")
    results = [analyze_geometry(pcb, net, short_mil) for pcb in boards(path)]
    if not results:
        raise ValueError("No PCB found in archive")
    return dict(version="0.2", file=Path(path).name, unit="mil", net=net, short_mil=short_mil,
                scope="Exact same-net, same-layer LINE endpoints. No arcs, pads, pours or DRC. Review only.",
                boards=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--net")
    parser.add_argument("--short-mil", type=float, default=2.0)
    args = parser.parse_args()
    print(json.dumps(review_geometry(args.archive, args.net, args.short_mil), ensure_ascii=False, indent=2))
