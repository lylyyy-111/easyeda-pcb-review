"""Differential / match-group checks over exact copper LINE endpoints."""
from collections import defaultdict
import json
import math
import re


def keyed(uid, kind):
    try:
        tag, value = json.loads(uid)
        if tag == kind:
            return value
    except (ValueError, TypeError):
        pass


def project_point(p, a, b):
    dx, dy = b[0]-a[0], b[1]-a[1]
    t = min(1, max(0, ((p[0]-a[0])*dx + (p[1]-a[1])*dy)/(dx*dx+dy*dy)))
    q = a[0]+dx*t, a[1]+dy*t
    return math.dist(p, q), p, q


def intersection(a, b, c, d):
    x, y = b[0]-a[0], b[1]-a[1]
    u, v = d[0]-c[0], d[1]-c[1]
    det = x*v-y*u
    if not det:
        return None
    h, k = c[0]-a[0], c[1]-a[1]
    t, s = (h*v-k*u)/det, (h*y-k*x)/det
    if 0 <= t <= 1 and 0 <= s <= 1:
        return t


def closest(a,b,c,d):
    t = intersection(a,b,c,d)
    if t is not None:
        p = a[0]+(b[0]-a[0])*t, a[1]+(b[1]-a[1])*t
        return 0, p, p
    return min(project_point(a,c,d), project_point(b,c,d),
               project_point(c,a,b), project_point(d,a,b))


def spacing(first, second):
    best = None
    for _, layer, a, b, w, uid in first:
        for _, other, c, d, v, vid in second:
            if other != layer:
                continue
            radius = (w+v)/2
            if best and max(min(a[0],b[0])-max(c[0],d[0]), min(c[0],d[0])-max(a[0],b[0]),
                            min(a[1],b[1])-max(c[1],d[1]), min(c[1],d[1])-max(a[1],b[1])) >= best["gap"]+radius:
                continue
            dist, p, q = closest(a,b,c,d)
            gap = dist-radius
            if not best or gap < best["gap"]:
                best = dict(gap=gap, layer_id=layer, line_ids=[uid,vid],
                            point=[(p[0]+q[0])/2,(p[1]+q[1])/2])
    return best


def discover(pcb, names, explicit):
    diff, match = defaultdict(set), defaultdict(set)
    groups, used, notes = [], set(), []
    for (kind, uid), v in pcb.items():
        if kind != "NET":
            continue
        name = keyed(uid, "NET")
        if not name:
            continue
        for key, target in [("differentialName",diff), ("equalLengthGroupName",match)]:
            if v.get(key):
                target[v[key]].add(name)
    for pair in explicit:
        if not used.intersection(pair):
            groups.append(("manual", " / ".join(pair), list(pair)))
            used.update(pair)
    for key, nets in sorted(diff.items()):
        if len(nets) != 2:
            notes.append(f"差分组 {key} 有 {len(nets)} 个成员，未自动配对")
        elif not used.intersection(nets):
            groups.append(("project",key,sorted(nets)))
        used.update(nets)
    for n in sorted(names - used):
        # Restrict guesses to common paired suffixes, with an exact mate.
        if n in used:
            continue
        mate = None
        if n.endswith("+"):
            mate = n[:-1]+"-"
        elif re.search(r"(?:[_./-]|USB\d*_?D|TX|RX|CLK|DATA|^D)P$", n):
            mate = n[:-1]+"N"
        elif re.search(r"_P\d+$",n):
            mate = re.sub(r"_P(\d+)$",r"_N\1",n)
        if mate and mate in names and mate not in used:
            groups.append(("suffix",n+" / "+mate,[n,mate]))
            used.update([n,mate])
    for key,nets in sorted(match.items()):
        if len(nets) >= 2:
            groups.append(("length",key,sorted(nets)))
        else:
            notes.append(f"等长组 {key} 成员不足，未比较")
    return groups, notes


def analyze_signals(pcb, lines, cfg, path_for):
    by_net = defaultdict(list)
    for line in lines:
        by_net[line[0]].append(line)
    arc_nets = {v.get("netName") for (kind,_),v in pcb.items() if kind == "ARC"}
    groups, notes = discover(pcb, set(by_net), cfg["pairs"])
    results, hits = [], []
    for source, label, nets in groups:
        lengths, invalid = {}, []
        for n in nets:
            paths = path_for(n)["paths"]
            lengths[n] = round(sum(p["length"] for p in paths),6)
            if len(paths) != 1 or paths[0]["ring"] or n in arc_nets:
                invalid.append(n)
        common = dict(group=label, source=source, nets=nets)
        row = dict(**common, lengths=lengths, uncertain=invalid, delta=None, min_gap=None)
        if not invalid:
            delta = round(max(lengths.values()) - min(lengths.values()),6)
            row["delta"] = delta
            if delta > cfg["skew_mil"]:
                hits.append(dict(**common,rule="length_delta",delta=delta, lengths=lengths,
                                 limit=cfg["skew_mil"]))
        if source != "length":
            gap = spacing(by_net[nets[0]],by_net[nets[1]])
            if gap is not None:
                gap["gap"] = round(gap["gap"],6)
                row["min_gap"] = gap["gap"]
                row["closest"] = gap
                if gap["gap"] < cfg["gap_mil"]:
                    hits.append(dict(**common,**gap,rule="pair_gap", limit=cfg["gap_mil"]))
        results.append(row)
    return dict(groups=results, hits=hits, notes=notes)
