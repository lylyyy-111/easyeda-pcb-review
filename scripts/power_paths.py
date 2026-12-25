"""v1.1: read-only LINE paths and necks on one named power net, in mil."""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
from width_steps import boards, copper_lines
from plated_pads import point_pad


def trace_paths(edges, adj):
    """Walk from ends and branches first, then collect isolated rings."""
    seen = set()
    for node in sorted(adj, key=lambda v: len(adj[v]) == 2):
        for first in adj[node]:
            if first in seen:
                continue
            current, eid = node, first
            path = []
            while eid not in seen:
                seen.add(eid)
                a, b, layer, width, ids = edges[eid]
                nxt = b if current == a else a
                path.append((current[:2], nxt[:2], layer, width, ids))
                current = nxt
                if len(adj[current]) != 2:
                    break
                i, j = adj[current]
                eid = j if i == eid else i
            yield path, current == node and len(adj[node]) == 2


def summarize(path, ring, ratio, minimum):
    # Rotate a ring to a width boundary so a narrow run cannot be split at the seam.
    if ring:
        cut = next((i for i, s in enumerate(path) if s[3] != path[i-1][3]), 0)
        path = path[cut:] + path[:cut]
    runs = []
    for a, b, layer, width, ids in path:
        if not runs or runs[-1]["width"] != width:
            runs.append(dict(start=a, width=width, length=0, line_ids=[], layers=[]))
        run = runs[-1]
        run["end"] = b
        run["line_ids"].extend(ids)
        run["length"] += math.dist(a, b)
        if not run["layers"] or run["layers"][-1] != layer:
            run["layers"].append(layer)
    hits = []
    for i, run in enumerate(runs):
        reasons = []
        if minimum is not None and run["width"] < minimum:
            reasons.append("below_min")
        if (ring and len(runs) > 1) or 0 < i < len(runs)-1:
            sides = [runs[i-1]["width"], runs[(i+1) % len(runs)]["width"]]
            if min(sides) / run["width"] >= ratio:
                reasons.append("neck")
                run["side_widths"] = sides
        if reasons:
            hits.append({**run, "length": round(run["length"], 6), "reasons": reasons})
    return dict(start=path[0][0], end=path[-1][1], ring=ring,
                layers=[s[2] for i, s in enumerate(path) if not i or s[2] != path[i-1][2]],
                length=round(sum(r["length"] for r in runs), 6),
                min_width=min(r["width"] for r in runs), max_width=max(r["width"] for r in runs),
                hits=hits)


def analyze_power(pcb, net, ratio, minimum):
    title, layers, _, lines, skipped = copper_lines(pcb, net)
    holes = defaultdict(list)
    for (kind, _), v in pcb.items():
        if kind == "VIA" and v.get("netName") == net:
            holes[v["centerX"], v["centerY"]].append(v)

    def node(p, layer):
        group = holes.get(p, [])
        pad = point_pad(pcb,net,p)
        if not group and pad and layer not in pad["unused"]:
            return (*p,None)
        if len(group) == 1 and group[0].get("viaType") == "NORMAL":
            if layer not in (group[0].get("unusedInnerLayers") or []):
                return (*p, None)
        return (*p, layer)

    groups = defaultdict(list)
    for _, layer, a, b, width, uid in lines:
        groups[layer, min(a,b), max(a,b), width].append(uid)
    adj = defaultdict(list)
    edges = []
    for (layer, a, b, width), ids in sorted(groups.items()):
        u, v = node(a, layer), node(b, layer)
        adj[u].append(len(edges))
        adj[v].append(len(edges))
        edges.append((u, v, layer, width, sorted(ids)))
    paths = [summarize(p, ring, ratio, minimum) for p, ring in trace_paths(edges, adj)]
    paths.sort(key=lambda p: (not p["hits"], p["min_width"], -p["length"]))
    return dict(board=title, layers=layers, checked_lines=len(lines), skipped_lines=skipped,
                duplicates_collapsed=len(lines)-len(edges), path_count=len(paths),
                count=sum(len(p["hits"]) for p in paths), paths=paths)


def review_power(path, net, ratio=2.0, min_width_mil=None):
    if not net or not net.strip():
        raise ValueError("Specify one exact power net name")
    if not math.isfinite(ratio) or ratio <= 1:
        raise ValueError("ratio must be finite and greater than 1")
    if min_width_mil is not None and (not math.isfinite(min_width_mil) or min_width_mil <= 0):
        raise ValueError("min_width_mil must be positive and finite")
    results = [analyze_power(pcb, net, ratio, min_width_mil) for pcb in boards(path,pads=True)]
    if not results:
        raise ValueError("No PCB found in archive")
    return dict(version="1.1", file=Path(path).name, net=net, unit="mil", ratio=ratio,
                min_width_mil=min_width_mil, boards=results,
                scope="Exact LINE endpoints with NORMAL vias and plated pad centers. No pours, arcs, via depth or current rating.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--net", required=True)
    parser.add_argument("--ratio", type=float, default=2.0)
    parser.add_argument("--min-width-mil", type=float)
    args = parser.parse_args()
    print(json.dumps(review_power(args.archive, args.net, args.ratio, args.min_width_mil),
                     ensure_ascii=False, indent=2))
