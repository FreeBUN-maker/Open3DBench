**MLS v2：扁平 SPEF 导入修复与官方评估闭环验证**

本轮保留全部历史产物，使用 `mls_v2_audit32_20261202` 标签复评存档 000—012，
并按原父状态比较收益。官方 evaluator 保持镜像内原实现；算法仅更改自己的
SPEF 导入与搜索接受流程。固定镜像 ID 为
`sha256:8a864301a76c7af524872704eec3e2b418d07149d59ce7400f9b56475676a28f`，
GRT/STA 重放为 8 线程，官方评估为历史运行所用的 32 线程。输入文件哈希
与每次提交、报告哈希保存在机器记录中。独立存档评估最多并发 4 个进程，
先完成第一批六次参照测量，再补齐其他候选；新搜索按候选串行验证。

**已完成的导入修复与 STA 重放**

新导入逻辑为扁平名称选择无冲突的层级分隔符，临时修改 SPEF `*DIVIDER`，
并在成功或异常时恢复原设置。导入警告、名称匹配失败或部分注释缺失导致
验证失败。反馈版本升级为 schema 3、`GRT_SPEF_flat_passive_HBT_3ohm_0.6ff_v3`；
新搜索拒绝使用旧模型快照。

存档 13 个状态全部重放成功，均为 4362 个 unannotated drivers、0 个
partially unannotated drivers。未注释 driver 数与已有官方报告一致，不能
将其描述为全设计寄生均完整。名称匹配的 OpenROAD 实测检查覆盖 `/`、bus
下标、合并后 HBT 网、分隔符碰撞、导入错误后的恢复和临时文件清理。

baseline 的修正后 TNS/WNS 为 −10146.58574 / −4.495555 ns；006 为
−10674.08721 / −4.594438 ns。006 相对 baseline 的 ΔTNS 为 **−527.50147 ns**、
ΔWNS 为 **−0.098883 ns**，会被原有 GRT 接受判据拒绝。

| Trial | 原父状态 | 原 GRT ΔTNS，ns | 修正 GRT ΔTNS，ns | 修正 GRT ΔWNS，ns |
|---|---|---:|---:|---:|
| 001 | 000 | +179.237 | −137.056 | −0.04585 |
| 002 | 000 | +164.299 | −351.332 | −0.02676 |
| 003 | 000 | +137.719 | −186.292 | −0.08140 |
| 004 | 000 | +187.367 | −214.020 | +0.10993 |
| 005 | 000 | +124.966 | −1713.229 | −1.03757 |
| 006 | 000 | +186.362 | −527.501 | −0.09888 |
| 007 | 006 | +12.636 | +280.562 | −0.20336 |
| 008 | 006 | +12.636 | +280.522 | −0.20336 |
| 009 | 006 | −51.584 | +123.375 | −0.07260 |
| 010 | 006 | −231.654 | +575.800 | +0.12202 |
| 011 | 006 | −231.654 | +575.759 | +0.12202 |
| 012 | 006 | −6.816 | −24.915 | −0.15782 |

正值表示改善。修正前 001—006 的 TNS 方向全部为正，修正后全部为负。
007—012 的父状态仍为 006；其中的正收益不能直接视为优于原始 baseline。
完整保护还包含 WNS、hold、slew 和 capacitance，修正后 12 个存档候选均不
通过旧 GRT 保护。固定候选的官方复评用于进一步检查方向与排序。

**首批六次官方参照测量**

| 产物 | 重复数 | 官方 TNS，ns | 官方 WNS，ns | DRC | DRT 线长，μm |
|---|---:|---:|---:|---:|---:|
| baseline / 000 | 2 | −8828.74 | −4.00944 | 4257 | 1378685.12 |
| 006 | 2 | −9049.43 | −4.13761 | 4151 | 1374686.32 |
| 004 | 1 | −8913.34 | −3.90330 | 4076 | 1384792.25 |
| v1 smoke | 1 | −8783.38 | −3.64110 | 4093 | 1373636.62 |

baseline 和 006 各自两次的四项质量指标均相同，观察到的 TNS 范围为 0 ns。
这些结果也与历史官方质量指标一致。004 的 TNS 比 baseline 恶化 84.60 ns，
线长增加 6107.13 μm，尽管 WNS 和 DRC 改善，仍不符合本轮保守保护。
006 的 ΔTNS 为 −220.69 ns、ΔWNS 为 −0.12817 ns，稳定复现错误接受后的退化。
v1 smoke 仍在四项指标上优于 baseline，作为版本升级的质量参照。

本次每次官方调用的墙钟耗时约 422—471 秒，官方报告内 evaluator 耗时约
413—461 秒；首批并发最多 4 个进程，重复测量阶段为 2 个进程，不能把这些
墙钟时间当成严格的串行 runtime 基准。0 ns 是两种产物的已观察重复范围，
其他候选仍通过边界复评和最终复评核对。

**已补齐的首组候选：修复后 GRT 仍有误拒**

001 的官方 TNS 比 baseline 改善 **227.24 ns**，WNS 改善 **0.31237 ns**，
DRC 和线长也未退化，首次测量通过全部官方保守保护。其修正后 GRT 却显示
TNS 恶化 137.06 ns、WNS 恶化 0.04585 ns，会被 GRT 拒绝。这是全部候选
继续官方评估的直接依据。最终发布仍须独立复评。

001—006 相对同一父状态 000，原 GRT 的 TNS 方向与官方一致 2/6，修正后
为 4/6；Spearman TNS 排序相关系数由 0.143 提升为 0.829。修复显著提高了
该组的排序一致性，但不能把负的 GRT ΔTNS 当成官方无收益的充分证据。
002 的官方 TNS/WNS 也改善，但 DRC 和线长退化，仍被保守保护拒绝。

**新搜索的接受与发布规则**

默认最多 12 个候选、每轮 3 个不同网优先、最多接受 4 网，总预算 10800 秒，
包含官方评估。相同父状态优先覆盖验证较少的网，再比较代理 utility 和候选
ID。默认继续关闭重定位、交换和 RC 树内部切分。

无 MLS 基线独立官方评估至少两次；全部成功完成 GRT 的候选均进入官方评估，
包括 GRT 时序或 slew/cap 保护拒绝的候选。官方合法性和提取后连通性必须
通过，TNS 改善必须超过实测重复范围，WNS、DRC、DRT 线长均不得退化。
同轮按官方 TNS、WNS、DRC、线长、trial 编号依次选优。临界结果增加复评；
入选方案最终独立复评，未达标即回退。发布前核对 ODB、guide、可选网映射
与官方评估所用产物的哈希。

缓存以产物、镜像 ID、全部输入哈希、线程数为键，并重验关键报告内容哈希。
基线首次测量可复用完全一致的缓存，后续基线重复、临界重复和最终复评强制
绕过缓存。GRT、预测、官方指标和各阶段
耗时分开记录。超时终止 Docker 容器及其客户端，保留先前验证产物。

**复现入口与记录**

```bash
export ALLOW_UNVERIFIED_IMAGE=1
export OPEN3DBENCH_CONTEST_IMAGE=sha256:8a864301a76c7af524872704eec3e2b418d07149d59ce7400f9b56475676a28f
python3 -B opt-code/mls_v2/experiment.py --label mls_v2_audit32_20261202 --stage all --jobs 4
CASE_NAME=bp_fe bash opt-code/mls_v2/run.sh mls_v2_official_20261202
```

存档复评支持 checkpoint 续跑；相同标签下拒绝改变输入或镜像环境。第一批
为 baseline 两次、006 两次、004 一次、v1 smoke 一次，再补齐其他 10 个候选。
每次官方评估写入独立报告目录。

机器记录：[存档重放与复评](../.contest/mls_v2/experiments/mls_v2_audit32_20261202/experiment.json)。
官方复评和新搜索完成后，在此追加实际结果与耗时；不将运行中的实验记为完成。

**后续单因素实验的顺序**

1. 对官方 reset→BTB 路径上的高扇出分支单独切分。`net1194` 的 703 个 sink
   仍被 `max_fanout=32` 排除；先针对分支设计候选，保持全局 fanout 上限。
2. 用实际 GRT 层分配校准预测 RC，核对 metal15/18 与 metal11/12 的差异、
   reset→BTB 逐段延迟、slew 和负载。保留完整全终点 STA，不统一缩放 TNS。
3. 纳入官方关键路径族，再单独研究减少背景网重布线与增量布线；通过背景网
   路由差异检查区分局部 HBT 修改与全局重布线贡献。

<!-- MLS_V2_LIVE_RESULTS -->

**实际实验进度与结果（自动更新）**

更新时间：2026-12-02 22:23:39 CST。
存档 STA：13/13；计划内官方评估：16/16。
001 的额外独立复评单列于重复数，不计入原定 16 次。

固定候选对照及 001 独立复评已完成，新搜索已完成。

| 产物 | 官方重复数 | TNS，ns | WNS，ns | DRC | 线长，μm | 原父状态 | 官方 ΔTNS，ns | 保守保护 |
|---|---:|---:|---:|---:|---:|---|---:|---|
| 000 | 2 | -8828.74 | -4.00944 | 4257 | 1378685.12 | — | +0.00 | 基线 |
| 001 | 2 | -8601.50 | -3.69707 | 4095 | 1378385.59 | 000 | +227.24 | 通过 |
| 002 | 1 | -8686.60 | -3.52344 | 4260 | 1379208.41 | 000 | +142.14 | official_drc_guard, official_wirelength_guard |
| 003 | 1 | -8850.44 | -4.18267 | 4437 | 1380030.68 | 000 | -21.70 | official_tns_not_above_noise, official_wns_guard, official_drc_guard, official_wirelength_guard |
| 004 | 1 | -8913.34 | -3.90330 | 4076 | 1384792.25 | 000 | -84.60 | official_tns_not_above_noise, official_wirelength_guard |
| 005 | 1 | -10556.40 | -4.94289 | 4364 | 1375294.51 | 000 | -1727.66 | official_tns_not_above_noise, official_wns_guard, official_drc_guard |
| 006 | 2 | -9049.43 | -4.13761 | 4151 | 1374686.32 | 000 | -220.69 | official_tns_not_above_noise, official_wns_guard |
| 007 | 1 | -9008.27 | -4.12746 | 4162 | 1373682.04 | 006 | +41.16 | official_drc_guard |
| 008 | 1 | -8972.65 | -3.92022 | 4177 | 1373763.07 | 006 | +76.78 | official_drc_guard |
| 009 | 1 | -8760.31 | -3.81723 | 4134 | 1380424.96 | 006 | +289.12 | official_wirelength_guard |
| 010 | 1 | -8688.94 | -3.75830 | 4246 | 1378607.93 | 006 | +360.49 | official_drc_guard, official_wirelength_guard |
| 011 | 1 | -8621.84 | -3.45924 | 4343 | 1378537.13 | 006 | +427.59 | official_drc_guard, official_wirelength_guard |
| 012 | 1 | -9151.41 | -4.35338 | 4448 | 1378519.59 | 006 | -101.98 | official_tns_not_above_noise, official_wns_guard, official_drc_guard, official_wirelength_guard |
| v1_smoke | 1 | -8783.38 | -3.64110 | 4093 | 1373636.62 | 000 | +45.36 | 参照 |

已观察重复 TNS 范围：0.00000 ns。
007—012 均相对原父状态 006 比较；它们的正增量不代表整体优于 000。

001 独立复评：再次通过全部保守保护。

| 同父状态组 | 有官方结果的候选数 | 原 GRT 方向一致 | 修正 GRT 方向一致 | 原 GRT Spearman | 修正 GRT Spearman |
|---|---:|---:|---:|---:|---:|
| 000 | 6 | 2/6 | 4/6 | 0.143 | 0.829 |
| 006 | 6 | 3/6 | 6/6 | -0.794 | 0.714 |

**新搜索实测**

候选已启动 12/12，已取得官方结果 12 个；已结束轮次中的接受数为 1。
运行记录：`.contest/mls_v2/bp_fe/mls_v2_official_20261202-65723f7358/mls_plan.json`。

| Trial | 父状态 | 网 | GRT 判据 | 官方 ΔTNS，ns | 状态 / 官方拒绝原因 |
|---|---:|---|---|---:|---|
| 001 | 0 | `bp_fe_pc_gen_1/genblk1_branch_prediction_1/btb_1/_1926_` | 拒绝 | +242.84 | rejected official_wirelength_guard |
| 002 | 0 | `net2209` | 拒绝 | +180.33 | rejected official_drc_guard |
| 003 | 0 | `bp_fe_pc_gen_1/genblk1_branch_prediction_1/btb_1/_1926_` | 拒绝 | -351.68 | rejected official_tns_not_above_noise, official_wns_guard, official_drc_guard, official_wirelength_guard |
| 004 | 0 | `net2209` | 拒绝 | +247.90 | accepted  |
| 005 | 0 | `bp_fe_pc_gen_1/genblk1_branch_prediction_1/btb_1/_1926_` | 通过 | +86.11 | rejected  |
| 006 | 0 | `net2209` | 拒绝 | -279.52 | rejected official_tns_not_above_noise, official_wns_guard, official_drc_guard, official_wirelength_guard |
| 007 | 4 | `bp_fe_pc_gen_1/genblk1_branch_prediction_1/btb_1/_1926_` | 拒绝 | -283.74 | rejected official_tns_not_above_noise, official_wns_guard, official_wirelength_guard |
| 008 | 4 | `net2451` | 拒绝 | -309.75 | rejected official_tns_not_above_noise, official_wns_guard, official_drc_guard |
| 009 | 4 | `bp_fe_pc_gen_1/genblk1_branch_prediction_1/btb_1/_1926_` | 拒绝 | -329.21 | rejected official_tns_not_above_noise, official_wns_guard, official_drc_guard |
| 010 | 4 | `net2451` | 拒绝 | -536.36 | rejected official_tns_not_above_noise, official_wns_guard, official_drc_guard, official_wirelength_guard |
| 011 | 4 | `bp_fe_pc_gen_1/genblk1_branch_prediction_1/btb_1/_1926_` | 拒绝 | -273.53 | rejected official_tns_not_above_noise, official_wns_guard, official_drc_guard, official_wirelength_guard |
| 012 | 4 | `net2451` | 拒绝 | +53.57 | rejected official_drc_guard |

新搜索完成：最终 trial 004，接受 1 个操作；停止原因 `time_or_trial_budget`。
官方 TNS -8580.84 ns（相对 baseline +247.90 ns），WNS -3.60134 ns，DRC 4105，线长 1377590.42 μm。
算法含官方评估墙钟 6988.08 秒（116.47 分钟），相对历史算法 912.43 秒为 7.66 倍，相对历史算法加一次官方评估 1336.43 秒为 5.23 倍。该比值受缓存命中及额外复评次数影响。
分阶段累计秒数：`{"baseline_seconds": 68.0101524349302, "candidate_seconds": 822.8428266532719, "planner_seconds": 5.671469001099467, "final_reroute_seconds": 0, "evaluator_seconds": 6053.868642250076}`。
最终发布产物哈希：`{"5_1_grt.odb": "e35154551c3e46cce3dacc9a31f78fe68e63721f6950d82f2660624355e130c6", "route.guide": "9a8a2130d426f066f7a448dad5d0e9d96e70ddf3d65f0a8a0c6b91bf24b495ba", "mls_net_map.json": null}`。
完整结果：`output/bp_fe/mls_v2_official_20261202/mls_plan.json`。


候选覆盖限制：修正后初始规划预览仅生成 48 个候选、覆盖 2 个网，未包含存档正收益 001 的 net1249。官方闭环可改进接受决策，但仍需单独改进关键网提案覆盖；本轮按计划保持提案开关不变，没有将存档 001 注入新搜索。
