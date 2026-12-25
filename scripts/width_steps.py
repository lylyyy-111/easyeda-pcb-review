"""Read-only EasyEDA Pro V4 LINE width transition review. Geometry in mil."""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path



def boards(path, extended=False, pads=False):
    pads = pads or extended
    kinds = {"META", "LINE", "LAYER", "VIA"}
    if pads:
        kinds.update({"PAD","COMPONENT","ATTR","PAD_NET"})
    if extended:
        kinds.update({"NET", "LAYER_PHYS", "POUR", "POURED", "ARC", "FILL"})
    from records import documents,reconcile
    if extended:
        kinds.update({"LAYER_FILL","TEARDROP"})
    docs=documents(path,kinds,pads,extended)
    library={uid:d for uid,d in docs["FOOTPRINT"] if uid}
    for uid,pcb in docs["PCB"]:
        if extended:
            pcb["DOC_INFO",""]={"uuid":uid}
            pcb["SCH_REVIEW",""]=reconcile(pcb,docs)
        if pads:
            from plated_pads import resolve_pads
            resolve_pads(pcb,library)
        yield pcb


def copper_lines(pcb, net):
    layers = {v["layerId"]: v["layerName"] for (k, _), v in pcb.items()
              if k == "LAYER" and v["layerType"] in {"TOP", "BOTTOM", "SIGNAL", "PLANE"}}
    if not layers:
        raise ValueError("No supported copper layers")
    vias = {(v.get("netName"), v["centerX"], v["centerY"])
            for (k, _), v in pcb.items() if k == "VIA"}
    lines = []
    title, skipped = "", 0
    for (kind, uid), row in pcb.items():
        if kind == "META":
            title = row.get("title", "")
        if kind != "LINE" or row["layerId"] not in layers:
            continue
        name = row.get("netName")
        if net is not None and name != net:
            continue
        a, b = (row["startX"], row["startY"]), (row["endX"], row["endY"])
        width = row["width"]
        if not name or a == b or width <= 0 or not all(map(math.isfinite, (*a, *b, width))):
            skipped += 1
            continue
        lines.append((name, row["layerId"], a, b, width, uid))
    return title, layers, vias, lines, skipped


def analyze(pcb, ratio, net):
    title, layers, vias, lines, skipped = copper_lines(pcb, net)
    ends = defaultdict(list)
    checked = len(lines)
    for name, layer, a, b, width, uid in lines:
        for x, y in (a, b):
            ends[name, layer, x, y].append((width, uid, math.dist(a, b)))
    hits = []
    for (name, layer, x, y), segments in ends.items():
        if len(segments) != 2:
            continue
        (lo, narrow_id, length), (hi, wide_id, _) = sorted(segments)
        if hi / lo >= ratio:
            hits.append(dict(net=name, layer_id=layer, layer=layers[layer], x=x, y=y,
                             narrow=lo, wide=hi, ratio=hi / lo, narrow_id=narrow_id,
                             narrow_segment_length=round(length, 4),
                             inside_round_cap=length + lo / 2 <= hi / 2,
                             wide_id=wide_id, via_center=(name, x, y) in vias))
    hits.sort(key=lambda h: (-h["ratio"], h["net"], h["layer_id"], h["x"], h["y"]))
    return dict(board=title, checked=checked, skipped=skipped, count=len(hits), hits=hits)


def review(path, ratio=2.0, net=None):
    if not math.isfinite(ratio) or ratio <= 1:
        raise ValueError("Width ratio must be finite and greater than 1")
    results = [analyze(pcb, ratio, net) for pcb in boards(path)]
    if not results:
        raise ValueError("No PCB found in archive")
    return dict(file=Path(path).name, unit="mil", min_ratio=ratio, net=net,
                scope="Review only. Two same-net LINE endpoints on one layer, exact coordinates. No pads, pours or DRC.",
                boards=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--ratio", type=float, default=2.0)
    parser.add_argument("--net")
    args = parser.parse_args()
    print(json.dumps(review(args.archive, args.ratio, args.net), ensure_ascii=False, indent=2))
