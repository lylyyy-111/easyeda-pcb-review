"""Read-only review for exported files or a temporary active-editor snapshot."""
from collections import Counter
import argparse
from datetime import datetime
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
from uuid import uuid4

from width_steps import boards, copper_lines, analyze
from geometry import analyze_geometry
from via_checks import analyze_vias
from power_paths import analyze_power
from signals import analyze_signals
from reference import analyze_reference
from copper import analyze_copper,trace
import power_review
import dc_sheet

BASE = Path(__file__).resolve().parent
DEFAULT = dict(ratio=2.0, short_mil=2.0, max_return_mil=50.0, min_width_mil=None,
               skew_mil=10.0, gap_mil=4.0, void_mil=20.0, return_mil=100.0,
               power_nets=None, signal_nets=None, pairs=[], reference_net="GND", reference_layers={},
               decap_mil=100.0,decap_return_mil=60.0,ic_refs=[],bga_refs=[],dc_cases=[],pdn_targets={})
POWER = re.compile(r"^(?:[+-]?\d+(?:\.\d+)?V\d*|V(?:CC|DD|DDA|BAT|BUS|IN|OUT|REF|SYS|CCIO|DDAUX|DDIO\d*|DDSDMMC|DDSMPS|CORE)|AVDD|DVDD)(?:[_-].*)?$",re.I)


def settings(custom=None):
    if custom is None:
        custom = {}
    if not isinstance(custom,dict) or set(custom)-set(DEFAULT):
        raise ValueError("配置必须是 JSON 对象，字段见 README.md 及 rules.json")
    cfg = DEFAULT | custom
    for key in ("ratio","short_mil","max_return_mil","min_width_mil","skew_mil","gap_mil","void_mil","return_mil","decap_mil","decap_return_mil"):
        v = cfg[key]
        if v is None and key=="min_width_mil":
            continue
        if type(v) not in (float,int) or not math.isfinite(v) or v < 0 or (
                key not in ("skew_mil","gap_mil","return_mil") and v==0) or (key=="ratio" and v<=1):
            raise ValueError(f"阈值无效 {key}")
    def name(s):
        return isinstance(s,str) and bool(s.strip())
    for key in ("power_nets","signal_nets"):
        v = cfg[key]
        if v is not None and (not isinstance(v,list) or not all(map(name,v))):
            raise ValueError(f"{key} 应为网络名称列表或 null")
    if not name(cfg["reference_net"]):
        raise ValueError("请指定参考网络")
    for key in ("ic_refs","bga_refs"):
        if not isinstance(cfg[key],list) or not all(map(name,cfg[key])):
            raise ValueError(f"{key} 应为位号数组")
    dc_sheet.validate(cfg["dc_cases"])
    targets=cfg["pdn_targets"]
    if not isinstance(targets,dict):
        raise ValueError("pdn_targets 应为按网名索引的对象")
    for net,t in targets.items():
        if (not name(net) or net==cfg["reference_net"] or not isinstance(t,dict)
                or set(t)!={"step_a","ripple_mv","hold_ns"}
                or any(type(v) not in (float,int) or not 1e-9<=v<=1e12 for v in t.values())):
            raise ValueError("pdn_targets 的每个电源网需要正数 step_a、ripple_mv、hold_ns")
    mapping = cfg["reference_layers"]
    if not isinstance(mapping,dict) or any(not str(k).isdigit() or type(v) is not int for k,v in mapping.items()):
        raise ValueError('参考层配置格式示例 {"1":15}')
    seen = set()
    if not isinstance(cfg["pairs"],list):
        raise ValueError("pairs 应为数组")
    for pair in cfg["pairs"]:
        if (not isinstance(pair,list) or len(pair)!=2 or not all(map(name,pair)) or
                pair[0]==pair[1] or seen.intersection(pair)):
            raise ValueError("手动差分对必须由不重复的两个网名组成")
        seen.update(pair)
    return cfg


def board_review(pcb,cfg):
    title,layers,_,lines,skipped = copper_lines(pcb,None)
    names = {l[0] for l in lines}
    width = analyze(pcb,cfg["ratio"],None)
    shape = analyze_geometry(pcb,None,cfg["short_mil"])
    via = analyze_vias(pcb,None,cfg["max_return_mil"])
    geometry={}
    copper = analyze_copper(pcb,lines,layers,geometry)
    hits = [dict(h,rule="width_step",point=[h["x"],h["y"]],line_ids=[h["narrow_id"],h["wide_id"]])
            for h in width["hits"]] + shape["hits"] + via["hits"]
    modeled=names|{row["net"] for row in copper["net_rows"]}
    power = sorted(({n for n in modeled if POWER.match(n)} if cfg["power_nets"] is None
                    else set(cfg["power_nets"])).union(cfg["pdn_targets"])-{cfg["reference_net"]})
    engineering=power_review.inspect(pcb,copper,geometry,power,cfg)
    geometry.clear()
    hits+=engineering.pop("hits")
    @lru_cache(None)
    def paths(n):
        return analyze_power(pcb,n,cfg["ratio"],cfg["min_width_mil"])
    power_rows = []
    for n in power:
        p = paths(n)
        power_rows.append(dict(net=n,path_count=p["path_count"],count=p["count"],
                               min_width=min((s["min_width"] for s in p["paths"]), default=None),
                               length=round(sum(s["length"] for s in p["paths"]),5)))
        for s in p["paths"]:
            hits.extend(dict(h,net=n,rule="power_neck" if "neck" in h["reasons"] else "power_min",
                             layer_ids=h["layers"]) for h in s["hits"])
    sig = analyze_signals(pcb,lines,cfg,paths)
    selected = set(cfg["signal_nets"]) if cfg["signal_nets"] is not None else names-set(power)-{cfg["reference_net"]}
    ref = analyze_reference(pcb,lines,layers,cfg,selected)
    hits += sig.pop("hits") + ref.pop("hits")
    hits = copper.pop("hits") + hits
    notes = engineering.pop("notes") + sig.pop("notes") + ref.pop("notes")
    if copper["skipped"] or via["pad_stats"].get("unresolved_components"):
        notes.append("部分图元未建模，请查看焊盘与通孔覆盖统计。分组不能证明断路")
    design=pcb.get(("SCH_REVIEW",""),dict(linked=False,pages=0,matched=0,differences=[]))
    if not design["linked"]:
        notes.append("无同板原理图关联，跳过跨图对照")
    if copper["zone_issues"]:
        notes.append(f'有 {len(copper["zone_issues"])} 条铜形或缓存无法归属或解析，未据此连接网络')
    if not lines:
        notes.append("未找到具名铜层直线，无法据此判断布线质量")
    if not sig["groups"]:
        notes.append("未识别到差分或等长组，可在配置中指定 pairs")
    if not power:
        notes.append("未选择电源网络，可在配置中指定 power_nets")
    missing = (set(power)|selected)-names
    if missing:
        notes.append("未找到对应直线的网络 — "+", ".join(sorted(missing)))
    if any(k=="ARC" and v.get("netName") for (k,_),v in pcb.items()):
        notes.append("圆弧参与支持范围内的接触判断，等长数据仍仅计直线")
    paths.cache_clear()
    names.update(r["net"] for r in copper["net_rows"])
    via_map = [[v.get("netName") or "",v["centerX"],v["centerY"],v.get("viaDiameter",0),uid]
               for (kind,uid),v in pcb.items() if kind=="VIA"]
    return dict(board=title,layers=layers,design=design,nets=len(names),skipped=skipped,lines=lines,vias=via_map,copper=copper,
                pad_joins=via["pad_joins"],pad_stats=via["pad_stats"],
                power=power_rows,engineering=engineering,groups=sig["groups"],reference=ref,notes=notes,
                hits=hits,counts=dict(Counter(h["rule"] for h in hits)))


def review(path,custom=None):
    path = Path(path)
    if path.suffix.lower() != ".epro2":
        raise ValueError("请使用未加密的 .epro2 工程导出文件")
    cfg = settings(custom)
    results = [board_review(pcb,cfg) for pcb in boards(path,extended=True)]
    if not results:
        raise ValueError("找不到 PCB 文档")
    return dict(version="4.0",source=dict(mode="file"), file=path.name, created=datetime.now().astimezone().isoformat(timespec="seconds"),
                unit="mil", settings=cfg, boards=results)


def compact(report,limit=30,offset=0,rule=None,net=None,between=None):
    if not 0<=limit<=200 or offset<0:
        raise ValueError("limit 取 0 到 200，offset 不能为负")
    summaries = []
    for board in report["boards"]:
        hits = [h for h in board["hits"] if (not rule or h["rule"]==rule) and
                (not net or h.get("net")==net or net in h.get("nets",[]))]
        c=board["copper"]
        pads=[p for p in c["pads"] if p["net"]==net]
        refs={p["ref"] for p in pads}
        parts=[p for p in c["parts"] if not net or refs.intersection(p["refs"])]
        parts.sort(key=lambda p:not any(r.startswith(("U","IC","Y","Q")) for r in p["refs"]))
        copper=dict(modeled_pads=len(c["pads"]),skipped=c["skipped"],part_count=len(parts),
                    parts=[dict(model=p["model"],refs=p["refs"][:8]) for p in parts[:24]],
                    net_pad_count=len(pads) if net else None,pads=pads[offset:offset+limit],
                    split_nets=sum(n["islands"]>1 for n in c["net_rows"]))
        copper.update(zone_count=len(c["zones"]),zone_records=len(c["zone_records"]),
                      skipped_zones=len(c["zone_issues"]),zone_issues=c["zone_issues"][:min(10,limit)],
                      net_summary=[row for row in c["net_rows"] if row["net"]==net],
                      zone_groups=[{k:v for k,v in row.items() if k!="rings"}
                                   for row in c["zones"] if row["net"]==net][offset:offset+limit])
        if between is not None:
            if len(between)!=2 or not all(isinstance(x,str) and x.strip() for x in between):
                raise ValueError("between 需要两个焊盘 ID 或位号.引脚")
            copper["path"]=trace(c,*between)
        d=board["design"]
        design=dict(d,total=len(d["differences"]),differences=d["differences"][offset:offset+limit])
        ref = board["reference"]
        summaries.append(dict(design=design,board=board["board"],lines=len(board["lines"]),vias=len(board["vias"]),
                         pad_stats=board["pad_stats"],pad_join_count=len(board["pad_joins"]),
                         counts=board["counts"],notes=board["notes"],groups=board["groups"],copper=copper,
                         power=board["power"],engineering=power_review.page(board["engineering"],net,offset,limit),
                         reference={k:v for k,v in ref.items() if k!="signals"},
                         matched=len(hits),hits=hits[offset:offset+limit]))
    return dict(version=report["version"],source=report["source"],net=net,unit="mil",file=report["file"],settings=report["settings"],
                offset=offset,limit=limit,boards=summaries)


def save_report(report,root):
    raw = json.dumps(report,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    template = (BASE/"report.html").read_text(encoding="utf-8")
    html = template.replace("__AUDIT_DATA__",raw.replace("<",r"\u003c").replace(">",r"\u003e").replace("&",r"\u0026"))
    folder = Path(root)/(datetime.now().strftime("%Y%m%d-%H%M%S")+"-"+uuid4().hex[:8])
    folder.mkdir(parents=True,exist_ok=False)
    (folder/"audit.json").write_text(raw,encoding="utf-8")
    dest = folder/"index.html"
    dest.write_text(html,encoding="utf-8")
    return dest


def run_file(path,config=None,out=None):
    rules = Path(config) if config else BASE/"rules.json"
    cfg = json.loads(rules.read_text(encoding="utf-8-sig"))
    return save_report(review(path,cfg),out or BASE.parent/"reports")


def run_live(config=None,out=None,expected=None):
    from online import review_live
    rules=Path(config) if config else BASE/"rules.json"
    cfg=json.loads(rules.read_text(encoding="utf-8-sig"))
    return save_report(review_live(expected,cfg,35),out or BASE.parent/"reports")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive",nargs="?",type=Path)
    parser.add_argument("--config")
    parser.add_argument("--out")
    parser.add_argument("--open",action="store_true")
    parser.add_argument("--live",action="store_true")
    parser.add_argument("--project")
    args = parser.parse_args()
    if args.live and args.archive or args.project and not args.live:
        parser.error("Use either --live [--project NAME] or an archive")
    if args.live and not args.open:
        print(run_live(args.config,args.out,args.project))
        return
    if args.archive and not args.open:
        print(run_file(args.archive,args.config,args.out))
        return
    import tkinter as tk
    from tkinter import filedialog, messagebox
    from concurrent.futures import ThreadPoolExecutor
    win = tk.Tk()
    win.withdraw()
    win.title("工程复核 4.0")
    try:
        import zones
    except ImportError as exc:
        messagebox.showerror("缺少几何库",str(exc),parent=win)
        win.destroy()
        return
    path = "当前活动 PCB" if args.live else args.archive or filedialog.askopenfilename(parent=win,title="选择嘉立创 EDA 工程导出文件",
                  filetypes=[("EasyEDA Pro","*.epro2")])
    if not path:
        win.destroy()
        return
    win.resizable(False,False)
    win.geometry(f"430x130+{max(0,win.winfo_screenwidth()//2-215)}+{max(0,win.winfo_screenheight()//2-65)}")
    tk.Label(win,text="正在连接嘉立创网关并检查…" if args.live else "正在复核工程快照…",font=("Microsoft YaHei",13,"bold")).pack(pady=(26,4))
    tk.Label(win,text=Path(path).name,wraplength=400).pack()
    win.deiconify()
    win.protocol("WM_DELETE_WINDOW",lambda:None)
    with ThreadPoolExecutor(1) as pool:
        task = pool.submit(run_live,args.config,args.out,args.project) if args.live else pool.submit(run_file,path,args.config,args.out)
        def poll():
            if not task.done():
                win.after(100,poll)
                return
            try:
                dest = task.result()
                try:
                    os.startfile(str(dest))
                except OSError:
                    messagebox.showinfo("报告已生成",str(dest),parent=win)
            except Exception as e:
                messagebox.showerror("未能生成报告",str(e),parent=win)
            win.destroy()
        win.after(100,poll)
        win.mainloop()


if __name__=="__main__":
    main()
