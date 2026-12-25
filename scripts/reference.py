"""Reference copper screening. Use cached solid fill only, never POUR outlines."""
from collections import defaultdict
import math
from signals import keyed, intersection


def ring(path, closed=True):
    if not path:
        raise ValueError()
    if path[0] == "CIRCLE":
        _,x,y,r = path
        if r <= 0:
            raise ValueError()
        pts = [(x+r*math.cos(i*math.pi/90), y+r*math.sin(i*math.pi/90)) for i in range(180)]
    else:
        pts = [(path[0],path[1])]
        i, mode = 2, "L"
        while i < len(path):
            if isinstance(path[i],str):
                mode = path[i]
                i += 1
            if mode == "L":
                pts.append((path[i],path[i+1]))
                i += 2
            elif mode == "ARC":
                theta = math.radians(path[i])
                if not 0 < abs(theta) < 2*math.pi:
                    raise ValueError()
                x,y = pts[-1]
                u,v = path[i+1:i+3]
                k = 0.5/math.tan(theta/2)
                cx,cy = (x+u)/2-(v-y)*k,(y+v)/2+(u-x)*k
                r, start = math.hypot(x-cx,y-cy), math.atan2(y-cy,x-cx)
                count = math.ceil(abs(math.degrees(theta))/2)
                for j in range(1,count):
                    t = start+theta*j/count
                    pts.append((cx+r*math.cos(t),cy+r*math.sin(t)))
                pts.append((u,v))
                i += 3
            else:
                raise ValueError()
    if len(set(pts)) < (3 if closed else 2) or not all(math.isfinite(k) for p in pts for k in p):
        raise ValueError()
    return pts


class Plane:
    # Horizontal strips index both ray crossings and segment-boundary intersections.
    def __init__(self):
        self.rows = defaultdict(list)
        self.parts = 0

    def stroke(self,paths,width):
        if not paths or not math.isfinite(width) or width <= 0:
            raise ValueError()
        for path in paths:
            if path[0]=="CIRCLE":
                raise ValueError()
            points = ring(path,False)
            for a,b in zip(points,points[1:]):
                length = math.dist(a,b)
                if not length:
                    continue
                angle = math.atan2(b[1]-a[1],b[0]-a[0])
                # Approximate round stroke ends by inscribed semicircles.
                outline = []
                for (x,y),base in [(a,angle+math.pi/2),(b,angle-math.pi/2)]:
                    for j in range(13):
                        t = base+j*math.pi/12
                        outline.extend((x+width/2*math.cos(t),y+width/2*math.sin(t)))
                self.add([outline])

    def add(self, paths):
        rings = [ring(p) for p in paths]
        if not rings:
            raise ValueError()
        edges = [(a,b) for pts in rings for a,b in zip(pts,pts[1:]+pts[:1]) if a != b]
        if any(abs(b[1]-a[1]) > 1e6 for a,b in edges):
            raise ValueError()
        for a,b in edges:
            for y in range(math.floor(min(a[1],b[1])/50),math.floor(max(a[1],b[1])/50)+1):
                self.rows[y].append((a,b,self.parts))
        self.parts += 1

    def inside(self,p):
        x,y = p
        active = set()
        for (x1,y1),(x2,y2),part in self.rows.get(math.floor(y/50),()):
            if (y1>y) != (y2>y) and x < (x2-x1)*(y-y1)/(y2-y1)+x1:
                active.symmetric_difference_update((part,))
        return bool(active)

    def gaps(self,a,b):
        cuts = {0.0,1.0}
        lo,hi = sorted((math.floor(a[1]/50),math.floor(b[1]/50)))
        rows = range(lo,hi+1) if hi-lo < 10000 else (y for y in self.rows if lo<=y<=hi)
        for y in rows:
            for c,d,_ in self.rows.get(y,()):
                t = intersection(a,b,c,d)
                if t is not None:
                    cuts.add(round(t,12))
        parts = sorted(cuts)
        def at(t):
            return (a[0]+(b[0]-a[0])*t,a[1]+(b[1]-a[1])*t)
        for t,u in zip(parts,parts[1:]):
            if not self.inside(at((t+u)/2)):
                yield at(t), at(u)


def analyze_reference(pcb, lines, layers, cfg, signals):
    ref = cfg["reference_net"]
    z, active, parent, planes, bad = {}, set(), {}, {}, set()
    notes, hits = [], []
    for (kind,uid),v in pcb.items():
        if kind == "LAYER_PHYS":
            lid = keyed(uid,"LAYER_PHYS")
            if lid in layers and isinstance(v.get("zIndex"),(int,float)):
                z[lid] = v["zIndex"]
        if kind == "LAYER" and v["layerId"] in layers and v.get("use",True):
            active.add(v["layerId"])
        if kind == "POUR" and v.get("netName")==ref and v.get("layerId") in layers:
            parent[uid] = v["layerId"]
    if ("ZONE_PLANES","") in pcb:
        from zones import ReferencePlane
        by_net,problems=pcb["ZONE_PLANES",""]
        planes={l:ReferencePlane(gs) for (n,l),gs in by_net.items() if n==ref}
        for issue in problems:
            if issue["net"]==ref and issue["layer_id"] in active:
                lid=issue["layer_id"]
                bad.add(lid)
                planes.setdefault(lid,Plane())
    else:
        raise ValueError("Missing copper model")
    stack = []
    if active and active <= z.keys() and len({z[i] for i in active}) == len(active):
        stack = sorted(active,key=z.get)
    else:
        notes.append("物理叠层缺失或顺序不唯一，未自动选择相邻参考层")
    mapping = {}
    for i,lid in enumerate(stack):
        candidates = [j for j in stack[max(0,i-1):i+2] if j!=lid and j in planes]
        if len(candidates)==1:
            mapping[lid] = candidates[0]
        elif len(candidates)>1:
            notes.append(f"层 {lid} 两侧均有 {ref} 覆铜，需指定参考层")
    for src,dst in cfg["reference_layers"].items():
        src = int(src)
        if src==dst or src not in layers or dst not in layers:
            notes.append(f"忽略无效层映射 {src} → {dst}")
        else:
            mapping[src] = dst
    if not planes:
        notes.append(f"未找到 {ref} 覆铜记录，未评估平面覆盖")
    if bad:
        notes.append(f"参考层 {sorted(bad)} 缓存缺失或包含未支持的路径，未作缺铜判断")
    usable = {lid for lid,p in planes.items() if p.parts and lid not in bad}
    ends = defaultdict(set)
    tested = total = 0
    unknown = set()
    for name,layer,a,b,width,uid in lines:
        if name not in signals or name==ref:
            continue
        total += 1
        ends[name,a].add(layer)
        ends[name,b].add(layer)
        target = mapping.get(layer)
        if target not in usable:
            unknown.add(layer)
            continue
        tested += 1
        for start,end in planes[target].gaps(a,b):
            length = math.dist(start,end)
            if length >= cfg["void_mil"]:
                hits.append(dict(rule="plane_gap", net=name, layer_id=layer, ref_layer=target,
                                 start=start,end=end, length=round(length,5), line_ids=[uid]))
    if unknown:
        notes.append(f"信号层 {sorted(unknown)} 没有唯一且可解析的参考面，已跳过覆盖检查")
    vias = [(v.get("netName"),(v["centerX"],v["centerY"]),uid,set(v.get("unusedInnerLayers") or []))
            for (k,uid),v in pcb.items() if k=="VIA" and v.get("viaType") in ("NORMAL","SUTURE")]
    grounds = [(p,skip) for n,p,_,skip in vias if n==ref]
    changes = skipped = 0
    for name,p,uid,skip in vias:
        ls = ends.get((name,p),set()) - skip
        if len(ls)<2:
            continue
        refs = {mapping.get(i) for i in ls}
        if None in refs:
            skipped += 1
            continue
        if len(refs)<2:
            continue
        changes += 1
        nearest = min((math.dist(p,q) for q,omit in grounds if not refs.intersection(omit)),default=None)
        if nearest is None or nearest > cfg["return_mil"]:
            hits.append(dict(rule="return_via",net=name,point=p,layer_ids=sorted(ls),ref_layers=sorted(refs),
                             via_ids=[uid],nearest=round(nearest,4) if nearest is not None else None,
                             limit=cfg["return_mil"]))
    return dict(stack=stack, mapping=mapping, usable_layers=sorted(usable), reference_net=ref,
                checked=tested, selected=total, transitions=changes, skipped_transitions=skipped,
                signals=sorted(signals),notes=notes,hits=hits)
