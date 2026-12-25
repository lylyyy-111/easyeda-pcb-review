"""Pin-level supply, bypass and BGA evidence from the existing copper graph."""
from collections import Counter,defaultdict
from math import dist
import re

from dc_sheet import estimates
from plated_pads import positive

BALL=re.compile(r"([A-Z]{1,3})([1-9]\d{0,3})$",re.I)
IC=re.compile(r"^(?:U|IC)\d",re.I)
CAP=re.compile(r"^C(?:\d|_)",re.I)


def nominal_uf(value):
    if not isinstance(value,str):
        return None
    text=value.strip().replace("μ","u").replace("µ","u")
    match=re.fullmatch(r"(\d+(?:\.\d+)?|\.\d+)\s*([pPnNuUm])[Ff]?",text)
    if not match:
        return None
    result=float(match[1])*{"p":1e-6,"n":.001,"u":1,"m":1000}[match[2].lower()]
    return result if positive(result) else None


def banks(caps,attrs,targets):
    # Each physical part enters exactly one (rail group, reference group) bin.
    buckets=defaultdict(list)
    for net,pairs in caps.items():
        for a,b in pairs:
            buckets[net,a["group"],b["group"]].append(a)
    rows=[]
    for net,group,ret in sorted(buckets):
        pads=buckets[net,group,ret]
        refs=sorted({a["ref"] for a in pads})
        values=[nominal_uf(attrs.get(ref,{}).get("Value")) for ref in refs]
        row=dict(net=net,group=group,return_group=ret,refs=refs,
                 nominal_uf=sum(v for v in values if v is not None),unknown=values.count(None))
        if net in targets:
            t=targets[net]
            # mV / A = mOhm, A * ns / mV = uF.
            row.update(target_mohm=t["ripple_mv"]/t["step_a"],
                       ideal_uf=t["step_a"]*t["hold_ns"]/t["ripple_mv"])
        rows.append(row)
    return rows


def label(p):
    return p["ref"]+"."+p["pin"] if p["ref"] else p["id"]


def grid(rows):
    # Use footprint-local coordinates. Rotation and bottom-side mirroring are immaterial.
    cells=set()
    xs,ys={},{}
    for pin,uid,net,x,y in rows:
        m=BALL.fullmatch(pin)
        if not m or x is None or y is None:
            continue
        cell=m[1].upper(),int(m[2])
        if cell in cells or xs.setdefault(cell[1],x)!=x or ys.setdefault(cell[0],y)!=y:
            return False
        cells.add(cell)
    return (len(cells)>=9 and len(cells)>=.8*len(rows) and min(len(xs),len(ys))>=3
            and len(set(xs.values()))==len(xs) and len(set(ys.values()))==len(ys))


def bridges(nodes,rails):
    """Iterative low-link DFS. Report vias whose removal separates terminal pads."""
    visited={}
    low={}
    counts={}
    for root,(n,kind,*_) in enumerate(nodes):
        if n not in rails or kind!="PAD" or root in visited:
            continue
        stack=[(root,None,iter(nodes[root][5]))]
        visited[root]=low[root]=len(visited)
        counts[root]=1
        while stack:
            i,parent,children=stack[-1]
            j=next(children,None)
            if j is not None:
                if j==parent:
                    continue
                if j in visited:
                    low[i]=min(low[i],visited[j])
                else:
                    visited[j]=low[j]=len(visited)
                    counts[j]=int(nodes[j][1]=="PAD")
                    stack.append((j,i,iter(nodes[j][5])))
                continue
            stack.pop()
            if parent is not None:
                if nodes[parent][1]=="VIA" and counts[i] and low[i]>=visited[parent]:
                    yield parent
                low[parent]=min(low[parent],low[i])
                counts[parent]+=counts[i]


def breakout(p,nodes,via_xy):
    """Follow a local chain only. A branched plane is not a unique fanout via."""
    prev=None
    i=p["node"]
    while True:
        nxt=[j for j in nodes[i][5] if j!=prev]
        if not nxt:
            return ("isolated" if prev is None else "stub"),None
        vias=[j for j in nxt if nodes[j][1]=="VIA"]
        if len(vias)==1:
            j=vias[0]
            return ("via" if j in via_xy else "via_local"),nodes[j][2]
        if len(nxt)!=1:
            return "branch",None
        j=nxt[0]
        kind=nodes[j][1]
        if kind!="LINE":
            return ("pad" if kind=="PAD" else "copper"),None
        prev,i=i,j


def inspect(pcb,c,geometry,power,cfg):
    from zones import s
    rails=set(power)
    ground=cfg["reference_net"]
    nodes=c["nodes"]
    inv=defaultdict(list)
    for ref,pin,uid,n,x,y in pcb.get(("PIN_INVENTORY",""),[]):
        inv[ref].append((pin,uid,n,x,y))
    byref=defaultdict(list)
    byid={}
    groups=Counter()
    hits=[]
    for p in c["pads"]:
        byid[p["id"]]=p
        byref[p["ref"]].append(p)
        groups[p["net"],p["group"]]+=1
    attrs={a.get("Designator"):a for a in pcb.get(("PART_ATTRS",""),{}).values()}
    holes=[]
    hole_ids=[]
    for (kind,key),v in pcb.items():
        if kind=="VIA" and v.get("viaType") in ("NORMAL","SUTURE") and positive(v.get("holeDiameter")):
            holes.append(s.Point(v["centerX"],v["centerY"]).buffer(v["holeDiameter"]/2,quad_segs=24))
            hole_ids.append(key)
    drill_index=s.STRtree(holes)
    via_xy={}
    changing=defaultdict(list)
    for i,(net,t,uid,g,ls,adj) in enumerate(nodes):
        if t!="VIA":
            continue
        # Only count a layer change when neighbors touch at distinct layers.
        touched=set()
        for j in adj:
            if len(nodes[j][4])==1:
                touched.update(nodes[j][4])
        if len(touched)>1:
            v=pcb["VIA",uid]
            via_xy[i]=(v["centerX"],v["centerY"])
            for l in touched:
                changing[net,g,l].append(i)

    def flag(rule,p,msg,others=(),extra=()):
        pads=[p,*others]
        hits.append(dict(rule=rule,net=p["net"],nets=list(dict.fromkeys(a["net"] for a in pads)),
                         refs=[label(a) for a in pads],point=p["point"],layer_id=p["layers"][0],
                         ids=[a["id"] for a in pads]+list(extra),message=msg))

    cuts=defaultdict(list)
    for i in sorted(set(bridges(nodes,rails))):
        n,t,uid,g,ls,_=nodes[i]
        if i in via_xy:
            cuts[n].append(uid)
            hits.append(dict(rule="supply_via",net=n,ids=[uid],point=via_xy[i],layer_ids=ls,
                             message=f"{n} 第 {g} 组移除此孔后焊盘分组，核对电流和并联通路"))
    counters=Counter(nodes[i][0] for i in via_xy)
    summary=[dict(net=r["net"],pads=r["pads"],groups=r["islands"],partial=r["partial"],
                  changing_vias=counters[r["net"]],critical_vias=cuts[r["net"]])
             for r in c["net_rows"] if r["net"] in rails]

    balls=[]
    packages=[]
    bga=set(cfg["bga_refs"])
    for ref,rows in sorted(inv.items()):
        if ref not in bga and not grid(rows):
            continue
        bga.add(ref)
        start=len(balls)
        for pin,uid,n,x,y in rows:
            p=byid.get(uid)
            role="unknown" if not n else "ground" if n==ground else "power" if n in rails else "signal"
            ball=dict(ref=ref,pin=pin,id=uid,net=n,role=role,state="unmodeled" if n else "unassigned",
                      drill_ids=[])
            balls.append(ball)
            if uid in geometry:
                placed,shape=geometry[uid]
                ball["point"]=placed["point"]
                ball["drill_ids"]=[hole_ids[j] for j in sorted(drill_index.query(shape,predicate="intersects"))]
                if ball["drill_ids"] and len(placed["layers"])==1:
                    flag("bga_drill",placed,f"{label(placed)} 球盘与过孔钻孔相交，核对填孔、电镀与封装工艺",
                         extra=ball["drill_ids"])
            if not p:
                continue
            route,via=breakout(p,nodes,via_xy)
            peers=groups[n,p["group"]]-1
            ball.update(group=p["group"],peers=peers,route=route,via=via,
                        state="isolated" if not p["contacts"] else "no_peer" if not peers else "linked")
            if not peers:
                rule="bga_isolated" if not p["contacts"] else "bga_peer"
                msg="未见同网接触" if not p["contacts"] else "有铜连接，组内未见其他焊盘"
                flag(rule,p,label(p)+" "+msg+"，核对保留脚、测试点与未建模铜形")
        counts=Counter(b["state"] for b in balls[start:])
        packages.append(dict(ref=ref,mode="manual" if ref in cfg["bga_refs"] else "grid",
                             total=len(rows),states=dict(counts)))

    caps=defaultdict(list)
    for ref,pins in byref.items():
        if not CAP.match(ref) or len(pins)!=2 or len(inv[ref])!=2:
            continue
        supply=next((p for p in pins if p["net"] in rails),None)
        ret=next((p for p in pins if p["net"]==ground),None)
        if supply and ret and supply!=ret:
            caps[supply["net"]].append((supply,ret))
    decaps=[]
    usage=Counter()
    for ref,pins in sorted(byref.items()):
        if not (IC.match(ref) or ref in bga or ref in cfg["ic_refs"]):
            continue
        returns=defaultdict(list)
        for terminal in pins:
            if terminal["net"]==ground:
                returns[terminal["group"]].append(terminal)
        for p in pins:
            n=p["net"]
            if n not in rails:
                continue
            candidates=caps.get(n,[])
            same=[(a,b) for a,b in candidates if a["group"]==p["group"]]
            possible=[(a,b) for a,b in same if b["group"] in returns]
            row=dict(ref=ref,pin=p["pin"],net=n,id=p["id"],point=p["point"],candidates=len(candidates),
                     same_supply=len(same),compatible=len(possible),reference=ground)
            decaps.append(row)
            if not possible:
                state=("missing" if not candidates else "supply_split" if not same else
                       "unknown_return" if not returns else "return_split")
                row["status"]=state
                reason=dict(missing="未识别到该电源对参考网的双端电容",supply_split="电容电源脚在其他连接组",
                            unknown_return="未识别到本器件参考脚",return_split="电容参考脚与器件参考脚分组")[state]
                flag("decap_match",p,label(p)+" "+reason)
                continue
            a,b=min(possible,key=lambda pair:(dist(p["point"],pair[0]["point"]),pair[0]["id"]))
            k=min(returns[b["group"]],key=lambda k:dist(k["point"],b["point"]))
            d=dist(a["point"],p["point"])
            r=dist(b["point"],k["point"])
            via_candidates=changing[ground,b["group"],b["layers"][0]]
            j=min(via_candidates,key=lambda j:dist(b["point"],via_xy[j]),default=None)
            via_dist=dist(b["point"],via_xy[j]) if j is not None else None
            row.update(status="matched",cap=a["ref"],value=attrs.get(a["ref"],{}).get("Value"),
                       supply_mil=round(d,4),return_mil=round(r,4),ic_ground=label(k),
                       cap_id=a["id"],return_id=b["id"],ground_id=k["id"],
                       opposite_side=set(a["layers"]).isdisjoint(p["layers"]),
                       via_id=nodes[j][2] if j is not None else None,
                       via_mil=round(via_dist,4) if j is not None else None)
            usage[a["id"]]+=1
            if d>cfg["decap_mil"]:
                flag("decap_far",p,f'{label(p)} 至 {label(a)} 投影 {d:.1f} mil，超过 {cfg["decap_mil"]} mil',[a])
            if r>cfg["decap_return_mil"] and (via_dist is None or via_dist>cfg["decap_return_mil"]):
                flag("decap_return",p,f'{label(b)} 至 {label(k)} 投影 {r:.1f} mil，阈值内未见同组换层孔',[a,b,k])
    for row in decaps:
        if "cap_id" in row:
            row["shared"]=usage[row["cap_id"]]

    dc=estimates(c,geometry[None],cfg["dc_cases"])
    for case in dc:
        if case.get("over_budget"):
            leg=case["legs"][0]
            hits.append(dict(rule="dc_drop",nets=case["nets"],layer_id=case["layer"],point=leg["point"],
                             ids=[uid for l in case["legs"] for uid in l["ids"]],
                             message=f'{case["source"]} → {case["load"]} 单层估算 {case["drop_mv"]:.3g} mV，预算 {case["budget_mv"]} mV'))
    totals=banks(caps,attrs,cfg["pdn_targets"])
    notes=["未找到指定 BGA 位号 "+ref for ref in sorted(bga-set(inv))]
    notes+=["电源预算未找到可汇总的双端电容 "+net for net in sorted(cfg["pdn_targets"].keys()-caps.keys())]
    notes+=["直流工况未计算 "+d["source"]+" → "+d["load"]+" · "+d["status"] for d in dc if d["status"]!="estimated"]
    return dict(rails=summary,dc=dc,banks=totals,decaps=decaps,packages=packages,balls=balls,hits=hits,notes=notes)


def page(data,net,offset,limit):
    out={}
    refs={b["ref"] for b in data["balls"] if b["net"]==net}
    for key,rows in data.items():
        filtered=[r for r in rows if not net or r.get("net")==net or net in r.get("nets",())
                  or (key=="packages" and r["ref"] in refs) or (key=="decaps" and r["reference"]==net)]
        out[key+"_count"]=len(filtered)
        out[key]=filtered[offset:offset+limit]
    return out
