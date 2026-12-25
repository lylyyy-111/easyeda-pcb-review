"""Read-only EasyEDA Pro routing v1.1: via and layer transition candidates."""
import argparse
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
from width_steps import boards, copper_lines
from plated_pads import point_pad


def analyze_vias(pcb, net, max_return_mil):
    title, layers, _, lines, skipped = copper_lines(pcb, net)
    # Keep all via types as boundaries, even when their spans are unknown.
    holes = defaultdict(list)
    types = Counter()
    for (kind, uid), v in pcb.items():
        if kind != "VIA" or not v.get("netName") or (net is not None and v["netName"] != net):
            continue
        point = v["centerX"], v["centerY"]
        holes[v["netName"], point].append((uid, v))
        types[v.get("viaType") or "UNKNOWN"] += 1

    edges = defaultdict(list)
    for name, layer, a, b, _, uid in lines:
        for p, q in ((a, b), (b, a)):
            edges[name, p].append((layer, q, uid))

    hits, pad_joins = [], []
    changes = {}
    for (name, p), group in holes.items():
        normal = sorted(i for i, v in group if v.get("viaType") == "NORMAL")
        if len(normal) > 1:
            hits.append(dict(rule="duplicate_via", net=name, point=p, via_ids=normal))
        arms = edges.get((name, p), [])
        if len(group) != 1 or not normal or len(arms) != 2:
            continue
        pair = {arm[0] for arm in arms}
        if len(pair) == 2 and not pair.intersection(group[0][1].get("unusedInnerLayers") or []):
            changes[name, p] = (normal[0], pair)

    for (name, p), arms in edges.items():
        if (name, p) in holes or len(arms) != 2 or arms[0][0] == arms[1][0]:
            continue
        join = dict(net=name, point=p,
                         layer_ids=sorted(a[0] for a in arms), line_ids=sorted(a[2] for a in arms))
        pad = point_pad(pcb,name,p)
        if pad and not set(join["layer_ids"]).intersection(pad["unused"]):
            pad_joins.append(dict(**join,pad_id=pad["pad_id"],ref=pad["ref"],pin=pad["pin"]))
        else:
            hits.append(dict(rule="layer_join_no_via", **join))

    # Follow a single layer through unbranched vertices. Stop at any via.
    for (name, start), (first, pair) in changes.items():
        for layer, point, uid in edges[name, start]:
            path = [uid]
            seen = {start}
            length = math.dist(start, point)
            while length <= max_return_mil and point not in seen:
                if point_pad(pcb,name,point):
                    break
                if (name, point) in holes:
                    end = changes.get((name, point))
                    if end and end[1] == pair and first < end[0]:
                        outer, = pair - {layer}
                        hits.append(dict(rule="short_return", net=name, via_ids=[first, end[0]],
                                         start=start, end=point, length_mil=round(length, 6),
                                         layer_ids=[outer, layer, outer], line_ids=path))
                    break
                arms = edges[name, point]
                if len(arms) != 2 or any(a[0] != layer for a in arms):
                    break
                seen.add(point)
                _, other, uid = arms[1] if arms[0][2] == uid else arms[0]
                length += math.dist(point, other)
                path.append(uid)
                point = other

    hits.sort(key=lambda h: (h["rule"], h["net"], h.get("point", h.get("start"))))
    counts = Counter(h["rule"] for h in hits)
    return dict(board=title, checked_lines=len(lines), skipped_lines=skipped,
                pad_joins=pad_joins,pad_stats=pcb.get(("PTH_STATS",""),{}),
                via_types=dict(types), checked_vias=sum(types.values()), layers=layers,
                counts={k: counts[k] for k in ("duplicate_via", "layer_join_no_via", "short_return")},
                count=len(hits), hits=hits)


def review_vias(path, net=None, max_return_mil=50.0):
    if not math.isfinite(max_return_mil) or max_return_mil <= 0:
        raise ValueError("max_return_mil must be finite and positive")
    results = [analyze_vias(pcb, net, max_return_mil) for pcb in boards(path,pads=True)]
    if not results:
        raise ValueError("No PCB found in archive")
    return dict(version="1.1", file=Path(path).name, unit="mil", net=net,
                max_return_mil=max_return_mil, boards=results,
                scope="Named nets, exact LINE endpoints. Plated pad centers only. No pours, arcs or blind spans. Review only.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--net")
    parser.add_argument("--max-return-mil", type=float, default=50.0)
    args = parser.parse_args()
    print(json.dumps(review_vias(args.archive, args.net, args.max_return_mil), ensure_ascii=False, indent=2))
