"""Capture the active PCB into RAM. No silent fallback to a previous design."""
import base64
import io
import json
from pathlib import Path
import shutil
import subprocess
from datetime import datetime

from width_steps import boards


MESSAGES = {
    "GATEWAY_TIMEOUT":"等待网关超时，请检查编辑器扩展的连接状态",
    "MULTIPLE_WINDOWS":"同时连接了多个编辑器窗口，无法确定目标",
    "NO_ACTIVE_PCB":"当前活动文档不是 PCB",
    "EDITOR_CHANGED":"导出时活动文档或工程状态改变",
    "PROJECT_MISMATCH":"当前工程与目标不符",
    "EXPORT_UNAVAILABLE":"无法导出工程，或文件超过 64 MiB",
    "EXPORT_TIMEOUT":"等待工程导出超时",
    "EDITOR_CLOSED":"编辑器已断开",
    "NO_PORT":"本机网关端口已占用",
}


def capture(expected_project=None,wait_seconds=20):
    if not 2 <= wait_seconds <= 120:
        raise ValueError("网关等待时间为 2 至 120 秒")
    if expected_project is not None and not expected_project.strip():
        raise ValueError("请提供完整工程名或省略该参数")
    command = shutil.which("node")
    if not command:
        raise RuntimeError("未找到本机 Node.js")
    result = subprocess.run([command,str(Path(__file__).with_name("live.mjs")),
                             json.dumps(expected_project),str(wait_seconds*1000)],
                            stdin=subprocess.DEVNULL,capture_output=True,timeout=wait_seconds+55,
                            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    if result.returncode:
        reason = result.stderr.decode("utf-8","replace").strip()[:260]
        message = next((msg for code,msg in MESSAGES.items() if code in reason),reason)
        raise RuntimeError("网关未能读取当前 PCB，未使用历史快照。"+message)
    return json.loads(result.stdout)


def select_live(data,expected_project=None):
    if not isinstance(data,dict) or not data.get("uuid") or not data.get("project"):
        raise ValueError("网关未提供 PCB 身份")
    if expected_project and data["project"] != expected_project:
        raise ValueError("工程名不匹配")
    raw = base64.b64decode(data["body"],validate=True)
    if len(raw)!=data["size"] or len(raw)>64*1024*1024 or not raw.startswith(b"PK"):
        raise ValueError("联机快照不完整")
    items = [b for b in boards(io.BytesIO(raw),extended=True)
             if b.get(("DOC_INFO",""),{}).get("uuid")==data["uuid"]]
    if len(items)!=1:
        raise ValueError("导出文件内找不到唯一对应的 PCB，已停止，未猜测板页")
    pcb=items[0]
    stored = {k:sum(kind==k for kind,_ in pcb) for k in ("LINE","VIA","COMPONENT")}
    counts = data.get("counts") or {}
    mismatch = [k for k in stored if k in counts and counts[k]!=stored[k]]
    source = dict(mode="gateway",project=data["project"],document=data["uuid"],
                  captured=datetime.now().astimezone().isoformat(timespec="seconds"),
                  live_counts=counts,export_counts=stored,divergent=mismatch)
    return pcb,source


def review_live(expected_project=None,custom=None,wait_seconds=20):
    from audit import settings,board_review
    cfg = settings(custom)
    pcb,source = select_live(capture(expected_project,wait_seconds),expected_project)
    board = board_review(pcb,cfg)
    if source["divergent"]:
        board["notes"].insert(0,"联机计数与导出不一致，需核对快照时效或统计范围。差异项 "+", ".join(source["divergent"]))
    elif len(source["live_counts"])!=3:
        board["notes"].insert(0,"未取得完整联机计数，几何结果以导出文件为准")
    else:
        board["notes"].insert(0,"当前板页与导出的直线、过孔和器件计数一致，未逐图元确认未保存改动")
    return dict(version="4.0",file=source["project"],unit="mil",settings=cfg,source=source,
                created=source["captured"],boards=[board])
