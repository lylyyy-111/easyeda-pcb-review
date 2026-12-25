"""Optional two-terminal, single-layer DC sheet estimates. All units explicit."""
import math

REQUIRED={"source","load","layer","current_a","sheet_mohm","grid_mil"}
OPTIONAL={"budget_mv","return_source","return_load"}


def validate(cases):
    if not isinstance(cases,list) or len(cases)>8:
        raise ValueError("dc_cases 应为数组，最多 8 项")
    for case in cases:
        if (not isinstance(case,dict) or not REQUIRED<=case.keys() or case.keys()-REQUIRED-OPTIONAL
                or ("return_source" in case)!=("return_load" in case)):
            raise ValueError("dc_cases 需要 source、load、layer、current_a、sheet_mohm、grid_mil。回流端须成对指定")
        if type(case["layer"]) is not int or case["layer"]<1:
            raise ValueError("layer 需要正整数层 ID")
        for key in case.keys()&{"source","load","return_source","return_load"}:
            if not isinstance(case[key],str) or not case[key].strip():
                raise ValueError(f"dc_cases 中的 {key} 应为焊盘 ID 或位号.引脚")
        for key in case.keys()&{"current_a","sheet_mohm","budget_mv","grid_mil"}:
            v=case[key]
            if type(v) not in (int,float) or not 1e-6<=v<=1e6:
                raise ValueError(f"dc_cases 中的 {key} 应为 1e-6 到 1e6 的数值")


def squares(shape,a,b,pitch):
    """Square grid with insulating edges and two equipotential electrodes."""
    from zones import s,np
    x,y,x1,y1=shape.bounds
    nx,ny=math.ceil((x1-x)/pitch),math.ceil((y1-y)/pitch)
    if nx*ny>60000:
        return "grid_limit",None
    yy,xx=np.indices((ny,nx))
    xx=x+pitch*(xx+.5)
    yy=y+pitch*(yy+.5)
    s.prepare(shape)
    inside=s.contains_xy(shape,xx,yy)
    coords=np.column_stack([xx[inside],yy[inside]])
    source=s.contains_xy(a,*coords.T)
    sink=s.contains_xy(b,*coords.T)
    if min(source.sum(),sink.sum())<2 or (source & sink).any():
        return "unresolved_contacts",None
    ids=np.full(inside.shape,-1)
    ids[inside]=np.arange(len(coords))
    edges=np.concatenate([np.column_stack((p.ravel(),q.ravel())) for p,q in
                          ((ids[:-1],ids[1:]),(ids[:,:-1],ids[:,1:]))])
    edges=edges[(edges>=0).all(axis=1)]
    # Do not jump across a sub-cell slot, even if both endpoints are copper.
    edges=edges[s.covers(shape,s.linestrings(coords[edges]))]
    i,j=edges.T
    size=len(coords)
    fixed=source|sink
    def laplacian(v):
        delta=v[i]-v[j]
        return np.bincount(i,delta,minlength=size)-np.bincount(j,delta,minlength=size)
    # Dirichlet solve via matrix-free conjugate gradients on the free nodes.
    v=source.astype(float)
    r=-laplacian(v)
    r[fixed]=0
    d=r.copy()
    rr=(r*r).sum()
    for _ in range(1600):
        if rr<1e-17:
            break
        w=laplacian(d)
        w[fixed]=0
        denom=(d*w).sum()
        if denom<=0:
            return "not_converged",None
        alpha=rr/denom
        v+=alpha*d
        r-=alpha*w
        new=(r*r).sum()
        d=r+d*(new/rr)
        rr=new
    else:
        return "not_converged",None
    # Unit voltage, one ohm per square. Dissipated power equals conductance.
    g=float(((v[i]-v[j])**2).sum())
    if not math.isfinite(g) or g<1e-7:
        return "no_grid_path",None
    return "estimated",1/g


def estimates(c,shapes,cases):
    from zones import s,BAD
    def pin(key):
        matches=[p for p in c["pads"] if p["id"]==key]
        if not matches:
            matches=[p for p in c["pads"] if p["ref"] and p["ref"]+"."+p["pin"]==key]
        return matches[0] if len(matches)==1 else None

    def leg(case,prefix):
        a,b=(pin(case[prefix+k]) for k in ("source","load"))
        if not a or not b:
            return {"status":"missing_or_ambiguous_pad"}
        n,l=a["net"],case["layer"]
        result=dict(net=n,ids=[a["id"],b["id"]],point=b["point"])
        def fail(status):
            return dict(result,status=status)
        if a==b or b["net"]!=n:
            return fail("invalid_pair")
        if a["group"]!=b["group"]:
            return fail("no_modeled_path")
        if l not in a["layers"] or l not in b["layers"]:
            return fail("off_layer")
        if any(row["net"]==n and row["partial"] for row in c["net_rows"]):
            return fail("partial_copper")
        if any(n in h.get("nets",[]) and h["rule"]=="copper_contact" for h in c["hits"]):
            return fail("foreign_contact")
        aa,bb=shapes[a["node"]][3],shapes[b["node"]][3]
        try:
            g=s.union_all([geom for j,(net,_,_,geom,ls) in enumerate(shapes)
                           if net==n and l in ls and c["nodes"][j][3]==a["group"]])
            g=next((part for part in s.get_parts(g) if part.intersects(aa) and part.intersects(bb)),None)
            if g is None:
                return fail("no_layer_path")
            vals=[]
            for pitch in (case["grid_mil"]*2,case["grid_mil"]):
                status,value=squares(g,aa,bb,pitch)
                if value is None:
                    return fail(status)
                vals.append(value)
        except BAD:
            return fail("geometry_error")
        change=abs(vals[0]/vals[1]-1)
        result["change_pct"]=round(100*change,3)
        if change>.10:
            return fail("unstable_mesh")
        return dict(result,status="estimated",r_mohm=vals[1]*case["sheet_mohm"])

    rows=[]
    for case in cases:
        legs=[leg(case,"")]
        if "return_source" in case:
            legs.append(leg(case,"return_"))
        row=dict(**case,legs=legs,nets=[p["net"] for p in legs if "net" in p])
        status=next((p["status"] for p in legs if p["status"]!="estimated"),"estimated")
        if status=="estimated" and len(set(row["nets"]))!=len(legs):
            status="invalid_return"
        if status=="estimated":
            resistance=sum(p["r_mohm"] for p in legs)
            mv=resistance*case["current_a"]
            row.update(r_mohm=resistance,drop_mv=mv,loss_mw=mv*case["current_a"],
                       over_budget=mv>case["budget_mv"] if "budget_mv" in case else None)
        row["status"]=status
        rows.append(row)
    return rows
