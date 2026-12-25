"""Local shape-contact graph. Do not claim connectivity through unmodelled copper."""
import math
from collections import defaultdict,Counter

from plated_pads import positive


def place(row,active):
    pad,uid,net,ref,comp=row
    spec=pad.get("defaultPad") or {}
    kind=spec.get("padType")
    w,h=spec.get("width"),spec.get("height")
    if not (positive(w) and positive(h)) or pad.get("specialPad") or pad.get("padOffsetX") or pad.get("padOffsetY"):
        return
    if kind not in ("RECT","ELLIPSE","OVAL"):
        return
    r=spec.get("radius",0) if kind=="RECT" else min(w,h)/2
    if type(r) not in (float,int) or not 0<=r<=min(w,h)/2:
        return
    x,y,angle=pad["centerX"],pad["centerY"],pad.get("padAngle",0)
    layer=pad["layerId"]
    if comp is not None:
        if comp.get("layerIdReplacements") or comp.get("layerId") not in (1,2):
            return
        if comp["layerId"]==2:
            y,angle=-y,-angle
            if layer in (1,2):
                layer=3-layer
            elif layer!=12:
                return
        a=math.radians(comp["angle"])
        x,y=comp["x"]+x*math.cos(a)-y*math.sin(a),comp["y"]+x*math.sin(a)+y*math.cos(a)
        angle+=comp["angle"]
    hole=pad.get("hole") or {}
    if layer==12:
        if pad.get("plated") is not True or not all(positive(hole.get(k)) for k in ("width","height")):
            return
        if max(hole["width"],hole["height"])>=min(w,h):
            return
        ls=active-set(pad.get("unusedInnerLayers") or [])
    elif positive(hole.get("height")):
        return
    else:
        ls=active & {layer}
    if ls:
        return dict(shape=kind,id=uid,net=net,ref=ref,pin=str(pad.get("num","")),point=(x,y),
                    layers=sorted(ls),width=w,height=h,radius=r,angle=angle)


def part_numbers(pcb):
    parts=defaultdict(set)
    for attrs in pcb.get(("PART_ATTRS",""),{}).values():
        ref=attrs.get("Designator")
        if not isinstance(ref,str):
            continue
        for key in ("Manufacturer Part","Manufacturer Part Number","MPN","制造商料号","器件型号"):
            v=attrs.get(key)
            if isinstance(v,str) and 2<=len(v.strip())<=90 and v.strip() not in {"~","N/A"}:
                parts[v.strip()].add(ref)
                break
    return [dict(model=k,refs=sorted(v)) for k,v in sorted(parts.items())]


def analyze_copper(pcb,lines,layers,geometry=None):
    from zones import s,rounded,load_zones,artwork,polygons,nearest_points
    active={v["layerId"] for (t,_),v in pcb.items() if t=="LAYER" and v.get("use",True) and v["layerId"] in layers}
    from zones import affinity,BAD
    sources,records,issues=load_zones(pcb,active)
    planes=defaultdict(list)
    holes=[]
    items=[]
    pins=[]
    regions=[]
    skipped=Counter()
    zone_ids=set()
    def add(n,t,i,g,ls):
        items.append((n,t,i,g,ls))
        return len(items)-1
    for n,l,a,b,w,i in lines:
        if l in active:
            add(n,"LINE",i,s.LineString([a,b]).buffer(w/2,quad_segs=24),[l])
    for (k,i),v in pcb.items():
        if k!="VIA":
            continue
        center=s.Point(v["centerX"],v["centerY"])
        thru=v.get("viaType") in ("NORMAL","SUTURE")
        d=v.get("holeDiameter")
        if thru and positive(d):
            holes.append(center.buffer(d/2,quad_segs=24))
        if not thru or not v.get("netName") or not positive(v.get("viaDiameter")) or (positive(d) and d>=v["viaDiameter"]):
            skipped["via"]+=1
            continue
        ls=active-set(v.get("unusedInnerLayers") or [])
        if ls:
            add(v["netName"],"VIA",i,center.buffer(v["viaDiameter"]/2,quad_segs=24),sorted(ls))
    for row in pcb.get(("PLACED_PADS",""),[]):
        try:
            pad=place(row,active)
        except BAD:
            pad=None
        if not pad:
            skipped["pad"]+=1
            continue
        x,y=pad["point"]
        w,h=pad["width"],pad["height"]
        if pad["shape"]=="ELLIPSE" and w!=h:
            g=affinity.scale(s.Point(x,y).buffer(1,quad_segs=48),w/2,h/2,origin=(x,y))
            g=affinity.rotate(g,pad["angle"],origin=(x,y))
        else:
            g=rounded(x,y,w,h,pad["radius"],pad["angle"])
        pins.append((add(pad["net"],"PAD",pad["id"],g,pad["layers"]),pad))
        if geometry is not None and pad["ref"]:
            geometry[pad["id"]]=(pad,g)
    for row in pcb.get(("DRILL_PADS",""),[]):
        pad,uid,net,ref,comp=row
        hole=pad.get("hole") or {}
        try:
            if not positive(hole.get("width")) or not positive(hole.get("height")):
                continue
            x,y,rot=pad["centerX"],pad["centerY"],pad.get("padAngle",0)
            if pad.get("padOffsetX") or pad.get("padOffsetY"):
                raise ValueError("offset")
            rot+=pad.get("relativeAngle",0)
            if comp is not None:
                if comp["layerId"]==2:
                    y,rot=-y,-rot
                a=math.radians(comp["angle"])
                x,y=comp["x"]+math.cos(a)*x-math.sin(a)*y,comp["y"]+math.sin(a)*x+math.cos(a)*y
                rot+=comp["angle"]
            w,h=hole["width"],hole["height"]
            radius={"ROUND":min(w,h)/2,"SLOT":min(w,h)/2,"RECT":0,"ROUND_RECT":hole.get("cornerRadius",0)}[hole.get("holeType","ROUND")]
            holes.append(rounded(x,y,w,h,radius,rot))
        except BAD:
            skipped["hole"]+=1
    for n,t,i,l,g in sources:
        zone_ids.add(add(n,t,i,g,[l]))

    # Material removed by drills can fragment a single pour or track.
    # Only actual PTH pads and through vias share an object across layers.
    cut_index=s.STRtree(holes)
    partition=[]
    bylayer=defaultdict(list)
    pin_map=dict(pins)
    pins=[]
    bad_nets={issue["net"] for issue in issues}
    for idx,(n,t,i,g,ls) in enumerate(items):
        if holes:
            cuts=cut_index.query(g,predicate="intersects")
            if len(cuts):
                mask=holes[cuts[0]] if len(cuts)==1 else s.union_all([holes[j] for j in cuts])
                g=g.difference(mask)
        fragments=list(polygons(g))
        if not fragments or (t in ("PAD","VIA") and len(fragments)!=1):
            skipped["cut"]+=1
            bad_nets.add(n)
            continue
        for geom in fragments:
            j=len(partition)
            partition.append((n,t,i,geom,ls))
            for l in ls:
                bylayer[l].append(j)
            if idx in pin_map:
                pins.append((j,pin_map[idx]))
            if idx in zone_ids:
                regions.append(j)
                if t in ("POUR","FILL","LAYER_FILL"):
                    planes[n,ls[0]].append(geom)
    pcb["ZONE_PLANES",""]=(planes,issues)
    hits=[]
    parent=list(range(len(partition)))
    neighbors=defaultdict(set)
    def root(i):
        while parent[i]!=i:
            parent[i]=parent[parent[i]]
            i=parent[i]
        return i

    # First connect without copper regions. Compare with the final grouping.
    zone_nodes=set(regions)
    later=[]
    pair_seen=set()
    def join(i,j):
        parent[root(i)]=root(j)
        neighbors[i].add(j)
        neighbors[j].add(i)
    for layer,indices in sorted(bylayer.items()):
        shapes=[partition[i][3] for i in indices]
        tree=s.STRtree(shapes)
        for i in indices:
            if i in zone_nodes:
                s.prepare(partition[i][3])
        for k,i in enumerate(indices):
            n,t,uid,geo,_=partition[i]
            for q in tree.query(geo):
                if q<=k:
                    continue
                j=indices[q]
                m,u,vid,other,_=partition[j]
                if not (other.intersects(geo) if j in zone_nodes else geo.intersects(other)):
                    continue
                if n==m:
                    if i in zone_nodes or j in zone_nodes:
                        later.append((i,j))
                    else:
                        join(i,j)
                else:
                    key=(layer,t,uid,u,vid)
                    if key in pair_seen:
                        continue
                    pair_seen.add(key)
                    pt=nearest_points(geo,other)[0]
                    hits.append(dict(rule="copper_contact",nets=[n,m],layer_id=layer,
                                     point=[round(pt.x,5),round(pt.y,5)],ids=[uid,vid],kinds=[t,u]))
    before=defaultdict(set)
    for i,pad in pins:
        before[pad["net"]].add(root(i))
    for i,j in later:
        join(i,j)

    # Deterministic group numbers shared by pins, copper and connection traces.
    groups=defaultdict(dict)
    def group(i):
        n=partition[i][0]
        return groups[n].setdefault(root(i),len(groups[n])+1)
    anchor=Counter(root(i) for i,_ in pins)
    groups_with_pins=defaultdict(lambda:defaultdict(list))
    for i,p in pins:
        p.update(group=group(i),contacts=len(neighbors[i]),node=i,
                 zone_contacts=sum(j in zone_nodes for j in neighbors[i]))
        groups_with_pins[p["net"]][p["group"]].append(p)
    nodes=[]
    for i,(n,t,uid,g,ls) in enumerate(partition):
        nodes.append([n,t,uid,group(i),ls,sorted(neighbors[i])])
    layers_out=[]
    floated=set()
    for i in regions:
        n,t,uid,g,ls=partition[i]
        pg=group(i)
        point=g.representative_point()
        point=[round(point.x,5),round(point.y,5)]
        count=anchor[root(i)]
        layers_out.append(dict(id=uid,net=n,layer_id=ls[0],kind=t,group=pg,node=i,
                               area=round(g.area,4),pad_count=count,point=point,rings=artwork(g)))
        if (not count and t in ("POUR","LAYER_FILL","FILL") and root(i) not in floated
                and groups_with_pins.get(n)):
            floated.add(root(i))
            hits.append(dict(rule="unanchored_zone",net=n,layer_id=ls[0],point=point,group=pg,ids=[uid]))
    rows=[]
    for n in sorted(groups):
        pieces=groups_with_pins[n]
        count=sum(map(len,pieces.values()))
        partial=n in bad_nets or None in bad_nets or bool(skipped) or bool(pcb.get(("PTH_STATS",""),{}).get("unresolved_components"))
        rows.append(dict(net=n,pads=count,islands=len(pieces),before=len(before[n]),
                         geometry_groups=len(groups[n]),partial=partial))
        if len(pieces)>1:
            reps=[v[0] for v in pieces.values()][:16]
            hits.append(dict(rule="pad_groups",net=n,groups=len(pieces),pads=count,
                             partial=partial,ids=[v["id"] for v in reps],
                             refs=[(v["ref"] or v["id"])+"."+v["pin"] for v in reps]))
    if geometry is not None:
        geometry[None]=partition
    return dict(pads=[p for i,p in pins],net_rows=rows,skipped=dict(skipped),nodes=nodes,
                zones=layers_out,zone_records=records,zone_issues=issues,parts=part_numbers(pcb),hits=hits)



def trace(c,start,end):
    from collections import deque
    def find(name):
        matches=[p for p in c["pads"] if p["id"]==name]
        if not matches:
            matches=[p for p in c["pads"] if p["ref"] and f'{p["ref"]}.{p["pin"]}'==name]
        return matches[0] if len(matches)==1 else None
    a,b=find(start),find(end)
    if not a or not b:
        return dict(status="missing_or_ambiguous_pad")
    if a["net"]!=b["net"]:
        return dict(status="different_nets",nets=[a["net"],b["net"]])
    queue=deque([a["node"]])
    prev={a["node"]:None}
    dest=b["node"]
    while queue and dest not in prev:
        j=queue.popleft()
        for k in c["nodes"][j][5]:
            if k not in prev:
                prev[k]=j
                queue.append(k)
    if dest not in prev:
        return dict(status="no_modeled_path",net=a["net"],groups=[a["group"],b["group"]])
    steps=[]
    while dest is not None:
        n,t,i,g,ls,_=c["nodes"][dest]
        steps.append(dict(kind=t,id=i,layers=ls,node=dest))
        dest=prev[dest]
    return dict(status="modeled_path",net=a["net"],group=a["group"],steps=steps[::-1])
