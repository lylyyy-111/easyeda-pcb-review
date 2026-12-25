"""Replay static EasyEDA record revisions, link only sheets with a proven BOARD owner."""
import json
import zipfile
from collections import defaultdict


def documents(path, kinds, pads, extended):
    wanted={"PCB":kinds}
    if pads:
        wanted["FOOTPRINT"]={"PAD"}
    if extended:
        wanted.update(SCH={"META"},SCH_PAGE={"META","COMPONENT","ATTR"})
    docs={}
    with zipfile.ZipFile(path) as archive:
        members=[m for m in archive.infolist() if m.filename.lower().endswith(".epru")]
        if any(m.flag_bits & 1 for m in members) or sum(m.file_size for m in members)>256*1024**2:
            raise ValueError("Encrypted or oversized epru stream")
        for member in members:
            doc=None
            with archive.open(member) as f:
                for raw in f:
                    line=raw.decode("utf-8-sig").strip().removesuffix("|")
                    if not line:
                        continue
                    a,b=line.split("||",1)
                    meta=json.loads(a)
                    k=meta["type"]
                    if k=="DOCHEAD":
                        head=json.loads(b)
                        typ=head["docType"]
                        client=str(head.get("client",""))
                        uid=head.get("uuid") or None
                        doc=None
                        if typ in wanted:
                            doc=docs.setdefault((typ,uid if uid else object()),{})
                        continue
                    if doc is None:
                        continue
                    if k!="DELETE_DOC" and "id" not in meta:
                        continue
                    key=meta.get("id","")
                    if isinstance(key,str) and key.startswith("["):
                        try:
                            key=json.dumps(json.loads(key),ensure_ascii=False,separators=(",",":"))
                        except ValueError:
                            pass
                    ticket=meta.get("ticket")
                    # Older synthetic/export streams without tickets have typed ids.
                    ident=("DELETE_DOC",) if k=="DELETE_DOC" else (k,key) if ticket is None else key
                    rank=(int(ticket or 0),client)
                    if ident in doc and rank < doc[ident][0]:
                        continue
                    if k not in wanted[typ] and k!="DELETE_DOC":
                        if ticket is not None:
                            doc[ident]=(rank,None,None)
                        continue
                    obj=json.loads(b) if b else None
                    doc[ident]=(rank,(k,key),obj)
    result=defaultdict(list)
    for (typ,key),doc in docs.items():
        flag=doc.get(("DELETE_DOC",))
        if flag and (flag[2] or {}).get("isDelete"):
            continue
        rows={k:v for _,k,v in doc.values() if k and k[0]!="DELETE_DOC" and v is not None}
        result[typ].append((key if isinstance(key,str) else None,rows))
    return result


def metadata(doc):
    return next((v for (k,i),v in doc.items() if k=="META"),{})


def attributes(doc):
    items={i:dict(v.get("attrs") or {}) for (k,i),v in doc.items() if k=="COMPONENT"}
    for (k,_),v in doc.items():
        if k=="ATTR" and v.get("parentId") in items and v.get("key"):
            items[v["parentId"]][v["key"]]=v.get("value")
    return items


def reconcile(pcb,docs):
    owner=metadata(pcb).get("board")
    sch={i for i,d in docs["SCH"] if i and owner and metadata(d).get("board")==owner}
    pages=[d for _,d in docs["SCH_PAGE"] if metadata(d).get("schematic") in sch]
    refs=defaultdict(list)
    rows=[]
    def read(d,source):
        for props in attributes(d).values():
            ref=props.get("Designator")
            if not isinstance(ref,str) or not ref.strip() or "?" in ref or ref.startswith("#"):
                continue
            refs[ref.strip()].append((source,props))
    read(pcb,"pcb")
    for page in pages:
        read(page,"sch")
    for ref,items in sorted(refs.items()):
        a=[p for s,p in items if s=="pcb"]
        b=[p for s,p in items if s=="sch"]
        if len(a)>1:
            rows.append(dict(ref=ref,field="PCB 位号重复",pcb=str(len(a)),sch=str(len(b))))
        if not pages:
            continue
        if not a or not b:
            rows.append(dict(ref=ref,field="仅原理图" if not a else "仅 PCB",pcb=str(len(a)),sch=str(len(b))))
            continue
        for field,keys in [("型号",("Manufacturer Part","Manufacturer Part Number","MPN","制造商料号")),
                           ("封装标识",("Footprint",)),("标称值",("Value",))]:
            def values(group):
                vals=set()
                for p in group:
                    for key in keys:
                        val=p.get(key)
                        if isinstance(val,str) and val.strip() not in ("","~","?","-"):
                            vals.add(val.strip())
                            break
                return vals
            x,y=values(a),values(b)
            if x and y and x!=y:
                rows.append(dict(ref=ref,field=field,pcb=" / ".join(sorted(x)),sch=" / ".join(sorted(y))))
    return dict(linked=bool(pages),pages=len(pages),differences=rows,
                matched=sum(len({s for s,_ in items})==2 for items in refs.values()))
