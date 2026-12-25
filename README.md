# EasyEDA PCB Review · 嘉立创 EDA 审板

[Apache-2.0](LICENSE) · [Skill 入口](SKILL.md) · [检查规则和参数](references/review.md) · [合成示例](checks/pdn.epro2)

只读复核嘉立创 EDA 专业版 V4 工程。既可作为 Codex Skill 和 MCP 服务使用，也能在命令行生成可离线浏览的交互报告，按网络、位号、球位或图元定位。

Read-only PCB review for EasyEDA Pro. Run on a local export or a connected editor, inspect copper connectivity, power distribution, decoupling and BGA fanout, and generate a standalone HTML report. The report and documentation are in Chinese.

|检查范围|报告中可以查看的证据|
|---|---|
|布线与换层|线宽变化、局部缩颈、重叠、锐角、过孔和通孔焊盘|
|覆铜与参考面|实际缓存铜形、钻孔与开窗、焊盘分组、跨层接触路径和参考面缺口|
|供电与去耦|关键换层孔、按连接组汇总的电容、回流距离、可选的单层压降估算|
|BGA|球位阵列、局部扇出、钻孔相交、未见对端的球位|
|同板设计对照|有明确归属的原理图页与 PCB 位号、型号、封装和标称值差异|

## 先跑合成样例

建议使用 Python 3.11 至 3.14。在终端克隆仓库并建立虚拟环境。

~~~sh
git clone https://github.com/lylyyy-111/easyeda-pcb-review.git
cd easyeda-pcb-review
python -m venv .venv
~~~

Windows PowerShell 可直接调用虚拟环境，避免修改系统 Python。

~~~powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -X utf8 scripts/audit.py checks/pdn.epro2 --config scripts/v4-example.json
~~~

macOS 或 Linux 使用下面的命令。

~~~sh
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -X utf8 scripts/audit.py checks/pdn.epro2 --config scripts/v4-example.json
~~~

打开命令输出的 index.html，或读取旁边的 audit.json。合成样例包含 9 个球位、3 个电源脚以及一组估算压降为 18.2 mV 的演示工况。它仅用于测试解析和报告，不能作为生产工程或设计约束。运行 `python scripts/make_demo.py` 可在本地重建样例。

## 使用自己的工程

以下示例假设已激活虚拟环境，也可直接使用上面的解释器路径。指定未加密的专业版 V4 导出文件。

~~~sh
python scripts/audit.py "board.epro2" --out reports
~~~

Windows 安装 tkinter 后也可双击 **一键审板.cmd**，或把文件拖到入口。默认配置在 [scripts/rules.json](scripts/rules.json)。通过 `--config` 指定自己的 JSON。电源网、差分对、参考层和距离阈值应按项目设置。默认不计算直流压降。

### 可选联机模式

需要 Node.js 20 或更高版本以及编辑器中可用的 Run API Gateway。只在可信本机环境中启用。网关使用 127.0.0.1 上的临时 WebSocket，按工程名和文档标识核对导出。编辑器网关扩展需单独准备。

~~~sh
npm ci --ignore-scripts
python scripts/audit.py --live --project "完整工程名"
~~~

Windows 也可打开 **联机审板.cmd**。工具不会保存工程、重铺铜、运行原生 DRC/ERC 或自动退回旧快照。若联机不可用，可显式选择导出文件。

### 作为 Skill 使用

将本仓库克隆到目标环境的技能目录，保持目录名 easyeda-pcb-review 和根目录 [SKILL.md](SKILL.md)。在该目录按上方说明安装依赖。重新加载技能后可输入「请用 $easyeda-pcb-review 只读检查指定的 .epro2，优先看供电、去耦和 BGA」。使用 Skill 本身无需启用 MCP。

### 可选 MCP 服务

运行 `python -m pip install -r requirements-mcp.txt`。将下面两个路径换成实际绝对路径。Windows 解释器位于 `.venv/Scripts/python.exe`。联机工具另需上述 Node.js 和网关。

~~~toml
[mcp_servers.easyeda_routing]
command = "/path/to/easyeda-pcb-review/.venv/bin/python"
args = ["-B", "-X", "utf8", "/path/to/easyeda-pcb-review/scripts/server.py"]
~~~

文件工具只接受 checks 目录内的相对路径。调用 `pcb_audit` 试用合成文件。

~~~json
{"snapshot":"pdn.epro2","net":"VDD","limit":10}
~~~

使用 `pcb_live_audit` 检查当前 PCB。另提供 `pcb_width_steps`、`pcb_trace_geometry`、`pcb_via_transitions` 和 `pcb_power_paths`。MCP 返回结构化结果，生成 HTML 请使用命令行入口。

## 测试

~~~sh
python -B -X utf8 -m unittest discover -s scripts
npm ci --ignore-scripts
npm test
~~~

测试使用合成数据和模拟网关，不需要真实 PCB。协议和几何限制见 [检查规则](references/review.md)。

## 数据与适用范围

- 工程与报告可能包含设计细节。将真实快照放在 checks 下的独立文件名中，避免覆盖受 Git 跟踪的 pdn.epro2。默认忽略其他工程、报告、依赖和环境文件。提交前仍要检查暂存区。
- 未覆盖的铜形、过期缓存或缺失库可能导致误判。距离为平面投影，单层直流模型不包含完整的多层和频域效应。结果供工程复核，不能直接用于生产签核。
- 这是独立社区项目，与嘉立创或 EasyEDA 官方无隶属关系。

## 开源许可

Copyright 2026 lylyyy-111. Licensed under the [Apache License, Version 2.0](LICENSE).
