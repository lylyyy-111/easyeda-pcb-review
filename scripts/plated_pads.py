"""Conservative plated-hole evidence. Never infer a net from the library."""
from collections import defaultdict
import json
import math


def positive(x):
    return type(x) in (int,float) and math.isfinite(x) and x > 0


def resolve_pads(pcb, library):
    attrs = {i:dict(v.get("attrs") or {}) for (k,i),v in pcb.items() if k=="COMPONENT"}
    pins = defaultdict(list)
    for (kind,uid),v in pcb.items():
        if kind=="ATTR" and v.get("parentId") in attrs and v.get("key"):
            attrs[v["parentId"]][v["key"]] = v.get("value")
        if kind=="PAD_NET":
            try:
                key = json.loads(uid)
                if isinstance(key,list) and len(key)==4 and key[0]=="PAD_NET":
                    pins[key[1],str(key[2])].append((key[3],v.get("padNet")))
            except (ValueError,TypeError):
                continue
    index = defaultdict(list)
    placed,drills,inventory = [],[],[]
    unresolved = excluded = 0

    def add(pad,uid,net,ref,comp=None):
        nonlocal excluded
        if comp is not None:
            inventory.append((ref,str(pad.get("num","")),uid,net,pad.get("centerX"),pad.get("centerY")))
        if net:
            placed.append((pad,uid,net,ref,comp))
        hole = pad.get("hole") or {}
        if isinstance(hole,dict) and positive(hole.get("width")):
            drills.append((pad,uid,net,ref,comp))
        if pad.get("layerId")!=12 or pad.get("plated") is not True:
            return
        if not isinstance(hole,dict) or not positive(hole.get("width")) or not positive(hole.get("height")):
            return
        shape = pad.get("defaultPad") or {}
        if (not net or not isinstance(shape,dict) or pad.get("specialPad") or
                pad.get("padOffsetX",0) or pad.get("padOffsetY",0) or
                not all(positive(shape.get(k)) for k in ("width","height")) or
                min(shape["width"],shape["height"]) <= max(hole["width"],hole["height"])):
            excluded += 1
            return
        x,y = pad.get("centerX"),pad.get("centerY")
        if not all(type(v) in (int,float) and math.isfinite(v) for v in (x,y)):
            excluded += 1
            return
        if comp is not None:
            if (comp.get("layerId") not in (1,2) or comp.get("layerIdReplacements") or
                    not all(type(comp.get(k)) in (int,float) and math.isfinite(comp[k]) for k in ("angle","x","y"))):
                excluded += 1
                return
            r = math.radians(comp["angle"])
            if comp["layerId"]==2:
                y = -y
            x,y = (comp["x"]+x*math.cos(r)-y*math.sin(r),
                   comp["y"]+x*math.sin(r)+y*math.cos(r))
        p = round(x,4),round(y,4)
        index[p].append(dict(net=net,point=p,pad_id=uid,ref=ref,pin=str(pad.get("num","")),
                             unused=pad.get("unusedInnerLayers") or []))

    for (kind,uid),pad in pcb.items():
        if kind=="PAD":
            add(pad,uid,pad.get("netName"),"")
    for cid,props in attrs.items():
        fp = props.get("Footprint")
        if not isinstance(fp,str) or fp not in library:
            unresolved += 1
            continue
        for (_,pid),pad in library[fp].items():
            choices = pins[cid,str(pad.get("num",""))]
            names = {name for key,name in choices if key in ("",pid)}
            net = names.pop() if len(names)==1 else None
            add(pad,cid+"/"+pid,net,props.get("Designator") or cid,pcb["COMPONENT",cid])
    pcb["PLACED_PADS",""] = placed
    pcb["PIN_INVENTORY",""] = inventory
    pcb["DRILL_PADS",""] = drills
    pcb["PART_ATTRS",""] = attrs
    pcb["PTH_INDEX",""] = {p:rows[0] for p,rows in index.items() if len(rows)==1}
    pcb["PTH_STATS",""] = dict(recognized=len(pcb["PTH_INDEX",""]),unresolved_components=unresolved,
                                 excluded=excluded,ambiguous=sum(len(v)>1 for v in index.values()))


def point_pad(pcb,name,p):
    item = pcb.get(("PTH_INDEX",""),{}).get((round(p[0],4),round(p[1],4)))
    return item if item and item["net"]==name else None
