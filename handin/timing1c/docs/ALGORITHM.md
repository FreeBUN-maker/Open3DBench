# 时序驱动两 HBT 金属层共享算法（timing1c）

## 版本与范围

本包冻结历史 `bp_fe` 最优时序/DRC 实验的算法、GRT 覆盖层与参数：
`TMLS_MAX_NETS=1`、`TMLS_TARGET_NET=net1388`。算法文件未作修改。
该实验配置针对公开用例调试，只在 `bp_fe` 上有完整历史评估记录，
不能宣称已满足八个公开用例与四个隐藏用例的验收要求。
运行入口保留此限制；取消限制或改变选网参数均属于新配置，必须重新评估。

## 共享线网选择与子网分配

读取 CTS 数据库、SDC 与 Liberty，通过 placement parasitics 下的最多 2000 条
负 slack 路径，统计 sink 出现次数、路径严重程度和最差 slack。候选为普通底层
信号网的 driver–sink 分支，排除 package pins、时钟/电源、已有 MLS/跨 die 子网、
多驱动网、宏块端点及超出扇出上限 32 的网络，分支 Manhattan 跨度至少 50 μm。
冻结实验将候选限制为 `net1388`，并非根据运行时数据自动选择全设计最佳网络。

候选分数为：

`500 × criticality + 100 × path_hits + span_um − 2 × stub_um − 5 × density − 2 × fanout`。

按分数降序选取至多一个可放置的分支。原网重命名为 `__MLS__S0__BOT`，
保留驱动端和未选中的 sinks；所选 sink 接到新建的 `__MLS__S2__BOT`；
`__MLS__S1__TOP` 连接两个新 HBT，形成 BOT→TOP→BOT 的单次往返路径。
所有原始非 HBT 元件位置、方向和原始端点均保留。

## HBT 增量布局

从已有 HBT 推断 6.4 μm 晶格。标记已有 HBT 及邻接网格为禁用区域，
检查新 HBT 的矩形边界与宏块相交。对 driver 和 sink 附近以方形环枚举站点，
搜索半径最多 10 个 pitch；找到站点且半径达到 3 时停止。
以接入线长度加 `0.35 × 局部标准单元密度` 选择站点，两个新站点的 Manhattan
间隔至少 8 个 pitch。HBT 分别使用 HBT_BOTIN、HBT_TOPIN master，命名为
LS_HBT_0、LS_HBT_1，并以 COVER 状态保留在提交 ODB 中。
现有 HBT 不移动。该站点启发式不能代替完整官方合法性与 DRC 检查。

## GRT 修改与执行

修改 OpenROAD GlobalRouter/FastRoute，支持每网路由层上下界，并在拓扑生成、
资源核算、maze 扩展、路径重建中约束层范围。所有子进程共用一次准备后的 ODB/DEF。
底层子网仅在 metal2–metal10 布线，上层子网在独立进程的 metal11–metal20 布线；
合并两份 guides 后，检查层归属、HBT/端点覆盖及 guide 连通性，再导入最终 ODB。
最终文件只含 GRT guides、HBT 实例和子网连接，不提前执行 DRT、不创建 HBT 固定 via。
标准 MLS 命名使 `mls_net_map.json` 不必提供。

## 输出、资源与局限

输出为 `5_1_grt.odb`，附带 `route.guide` 与候选报告以供复核。官方评估器应从 ODB
重新生成规范 DEF/guide，进行逻辑等价、HBT、层归属检查及 DRT/DRC/STA。
本包仅调用 CPU，默认 32 线程，允许通过 HANDIN_THREADS 下调至 1–32。
上层/最终化子进程顺序执行；父进程在等待子进程时不同时执行另一个路由任务。

局限包括：固定目标网、单分支切分、基于 placement 的时序近似、局部密度替代
精确拥塞、没有完整候选 GRT/STA 回滚选择，且未完成全部公开/隐藏用例验证。
历史 evaluator 时间不包含完整算法/GRT 时间，不能用其替代官方 Runtime 分数。
