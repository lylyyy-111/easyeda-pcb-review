"""Geometry of cached copper. Reads existing local Shapely. Never rebuilds POUR."""
import math
from collections import defaultdict
from signals import keyed

import shapely as s
import numpy as np
from shapely import affinity
from shapely.errors import GEOSException
from shapely.ops import nearest_points

BAD=(ValueError,TypeError,KeyError,IndexError,OverflowError,AttributeError,GEOSException)


def rounded(x,y,w,h,r,angle):
    if not (w>0 and h>0 and 0<=r<=min(w,h)/2):
        raise ValueError("pad dimensions")
    u,v=w/2-r,h/2-r
    if u==v==0:
        g=s.Point(x,y)
    elif not u or not v:
        g=s.LineString([(x-u,y-v),(x+u,y+v)])
    else:
        g=s.box(x-u,y-v,x+u,y+v)
    if r:
        g=g.buffer(r,quad_segs=24)
    return affinity.rotate(g,angle,origin=(x,y)) if angle else g


def curve(p,closed):
    from reference import ring
    if p[0]=="R":
        _,x,y,w,h,deg,r=p
        return list(rounded(x+w/2,y-h/2,w,h,r,deg).exterior.coords)
    if p[0]=="CIRCLE":
        _,x,y,r=p
        if not r>0:
            raise ValueError("empty circle")
        return list(s.Point(x,y).buffer(r,quad_segs=48).exterior.coords)
    pts=ring(p,closed)
    if closed and pts[-1]!=pts[0]:
        pts.append(pts[0])
    return pts


def polygons(g):
    if g.is_empty:
        return
    if g.geom_type=="Polygon":
        yield g
    elif hasattr(g,"geoms"):
        for child in g.geoms:
            yield from polygons(child)


def paint(paths,fill,width):
    if not paths or not math.isfinite(width) or width<0 or (not fill and not width):
        raise ValueError("missing shape")
    curves=[curve(p,fill) for p in paths]
    if fill:
        rings=[s.Polygon(c) for c in curves]
        if not all(s.is_valid(rings)) or any(p.area<=0 for p in rings):
            raise ValueError("invalid ring")
        # One fill uses parity across subpaths. Distinct fills are additive.
        if len(rings)==1:
            yield rings[0]
        else:
            yield parity(rings)
    if width>0:
        for c in curves:
            yield s.LineString(c).buffer(width/2,quad_segs=16)


def parity(rings):
    # Pairwise XOR tree avoids a long sequence of overlays against the full plane.
    while len(rings)>1:
        rings=[rings[i].symmetric_difference(rings[i+1]) if i+1<len(rings) else rings[i]
               for i in range(0,len(rings),2)]
    return rings[0]


def load_zones(pcb,active):
    caches={keyed(i,"POURED"):v for (k,i),v in pcb.items() if k=="POURED"}
    parents={i for k,i in pcb if k=="POUR"}
    issues=[]
    pieces=[]
    summary=[]
    def issue(uid,kind,lid,n,why):
        issues.append(dict(id=uid,kind=kind,layer_id=lid,net=n,reason=why))
    for i in caches:
        if i not in parents:
            issue(i,"POURED",None,None,"缺少父 POUR，无法确认层和网络")
    def parse(kind,i,v,lid):
        n=v.get("netName")
        if lid not in active:
            if kind in ("POUR","LAYER_FILL"):
                issue(i,kind,lid,n,"层未启用或不属于铜层")
            return
        if not n or v.get("isBridgingCopper") or v.get("networkList"):
            issue(i,kind,lid,n,"无明确单一网络或跨网铜")
            return
        try:
            if kind=="POUR":
                if i not in caches:
                    issue(i,kind,lid,n,"未见实际铺铜缓存")
                    return
                data=caches[i].get("pourFill")
                if not data:
                    issue(i,kind,lid,n,"铺铜结果为空")
                    return
                shapes=[]
                for part in data:
                    if type(part.get("fill")) is not bool:
                        raise ValueError("unknown paint")
                    shapes.extend(paint(part["path"],part["fill"],part.get("strokeWidth",0)))
            elif kind=="ARC":
                if v.get("arcType","DOT")!="DOT":
                    raise ValueError("center arc")
                shapes=list(paint([[v["startX"],v["startY"],"ARC",v["angle"],v["endX"],v["endY"]]],False,v["width"]))
            elif kind=="TEARDROP":
                shapes=list(paint([v["path"]],True,0))
            else:
                if v.get("fillStyle","PLANE" if kind=="LAYER_FILL" else "SOLID") not in ("SOLID","PLANE"):
                    raise ValueError("grid is not solid")
                if v.get("layerId",lid)!=lid:
                    raise ValueError("ambiguous layer")
                shapes=list(paint(v["path"],True,v.get("width",0)))
            geom=s.union_all(shapes)
            if geom.is_empty or not geom.is_valid:
                raise ValueError("invalid copper")
            parts=list(polygons(geom))
            if not parts:
                raise ValueError("no area")
        except BAD:
            issue(i,kind,lid,n,"路径、描边或几何不支持，整条记为未覆盖")
            return
        summary.append(dict(id=i,kind=kind,net=n,layer_id=lid,pieces=len(parts)))
        pieces.extend((n,kind,i,lid,g) for g in parts)
    for (kind,i),v in pcb.items():
        if kind in {"POUR","FILL","ARC","TEARDROP"}:
            parse(kind,i,v,v.get("layerId"))
        if kind=="LAYER_FILL":
            for index,part in enumerate(v.get("fill") or []):
                parse(kind,part.get("id") or f"{i}/{index}",part,keyed(i,"LAYER_FILL"))
    return pieces,summary,issues


def artwork(g):
    return [[[round(x,5),round(y,5)] for x,y in r.coords]
            for r in [g.exterior,*g.interiors]]


class ReferencePlane:
    def __init__(self,parts):
        self.shape=s.union_all(parts)
        self.parts=len(parts)
        s.prepare(self.shape)

    def gaps(self,a,b):
        line=s.LineString([a,b])
        if self.shape.covers(line):
            return
        for piece in s.get_parts(line.difference(self.shape)):
            if piece.geom_type=="LineString" and not piece.is_empty:
                yield tuple(round(x,9) for x in piece.coords[0]),tuple(round(x,9) for x in piece.coords[-1])
