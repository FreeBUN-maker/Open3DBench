# MLS v3 Course Project Report

课程要求见 [`../project.pdf`](../project.pdf) 第 2 页：使用 **ACM 双栏会议模板，最多 4 页**。本报告采用官方 `acmart` 类的 `sigconf` 格式；已编译为 **4 页，含参考文献**。正文为英文。

- `report.pdf`：供审阅的报告。
- `report.tex`、`results_table.tex`：可编辑的 LaTeX 源码和由已审计数据生成的结果表。
- `results.json`：原始 checkpoint 的状态、配置、测量值、哈希、候选接受/拒绝记录及证据索引。
- `evidence/`：入选方案、baseline 及未完成 `bp_be` 实验的官方 `metrics.json`、`legality.json`、`route_connectivity.rpt` 小型副本；不包含大 ODB。
- `collect_results.py`：只读核验现有实验并生成结果附件，**不会启动 GRT、下载评测数据、运行 evaluator 或恢复旧实验**。

报告覆盖问题定义和 baseline、算法的自然语言与数学描述、执行流程、官方评测协议、质量结果、运行成本及局限。代码仓库链接已写入正文。提交前请将 `report.tex` 的 `Course Project Team` 替换为实际姓名/学号；当前未提供成员信息，因此没有代填。课程另要求 slides；本次请求仅处理 report。

## 本次采用的评测证据

截至北京时间 **2026-12-13**，已完成 `bp_fe` 的 coverage/cold/warm 三个实验臂，分别评测 12/12/40 个新候选。完整冷启动最优方案将 `net1194` 的 **5/703** 个 sink 迁移，经三次官方测量得到 TNS −8486.05 ns、WNS −3.33646 ns、DRC 4176、线长 1373795.59 μm；warm 复用同一方案并追加两次测量，共五次。不存在新的 warm 收益。

`bp_be` 已评测 6/12 个新候选，均未同时通过原始 baseline 的保护条件；它没有完成搜索或发布最终方案。其余六例尚无 v3 迁移评测。全 study 只有 3/10 阶段完成，checkpoint 为 `waiting_resource`，旧 Markdown 自动报告里的 `running` 状态已过时。报告按 checkpoint 和官方记录写明这一限制，没有把公开八例 baseline 表当成 v3 结果。

本轮直接复用现有官方本地评测，未启动长实验。原有实验恢复入口及 30 分钟监控代码仍在 `opt-code/mls_v3/study.py`、`monitor.py`；本次没有调用启动、恢复、安装监控或修改 cron 的命令。

## 重建

从仓库根目录核验已有证据并更新表格（需要当前本地 `.contest/`、`output/`、`reports/`）：

```bash
python -B docs/course_project/collect_results.py
```

编译可使用已安装的 TeX Live/MiKTeX（含 `acmart`）或 Tectonic：

```bash
cd docs/course_project
latexmk -pdf -interaction=nonstopmode -halt-on-error report.tex
# 或
tectonic report.tex
```

`results_table.tex` 和证据副本随报告保留，因此仅编译报告无需开发机的大型实验产物。核验脚本另外检查官方 legality、提取后连通性、三类报告哈希、环境指纹和入选提交哈希；它不以单独存在的 `metrics.json` 作为评测成功证据。
