# MLS v3

v3 在固定官方 evaluator 上搜索：TNS 优先，候选的最差 WNS、DRC、线长相对原始 baseline 的最好重复测量值保护。GRT 判据仅作诊断；每个成功 GRT 候选都运行官方 DRT/RCX/STA。v2 代码、官方 evaluator 和提交格式保持不变。

候选持续扫描至至少 32 个网有合法提案，不再用两侧最近 pin 距离 50 μm 作硬过滤。每批 6 个提案按时序/拥塞几何/确定性探索分配 3/2/1，先覆盖未试网及分区。普通网使用几何树与 RC 树切分并集；官方关键高扇出网仅切迁移不超过 32 个 sink 的 RC 子树。每个状态最多新增 4 个 MLS 网；保留 3 个官方验证且优于 baseline 的多样状态，支持替换切分及新增 HBT 四邻点搜索。原始 3D 网 HBT 不移动。

补充时序从保留的官方 DRT ODB/SPEF/SDC 独立重放。按官方配置的 Liberty **读取顺序**加载；glob 顺序即使不缺库，也会改变默认 STA 条件。逐终点导出 slack≤0.1 ns 的路径，为最差 1024 个终点各取至多三条竞争路径；检查全终点 TNS、官方舍入精度及违例终点覆盖。该反馈不修改官方指标。代理几何路径与按 die/方向/线长桶统计的实测层 RC 分开，低于 10 样本回退到 die/方向分布。代理收益为负或不可算均不淘汰提案。

```bash
# 固定八例、镜像、输入和预算，准备可恢复记录
python3 -B opt-code/mls_v3/study.py prepare --work .contest/mls_v3/experiments/mls_v3_20261203
python3 -B opt-code/mls_v3/study.py status --work .contest/mls_v3/experiments/mls_v3_20261203
# 实现验证通过即可独立启动；会话服务故障不阻塞实验：
python3 -B opt-code/mls_v3/study.py launch --work .contest/mls_v3/experiments/mls_v3_20261203
python3 -B opt-code/mls_v3/study.py resume --work .contest/mls_v3/experiments/mls_v3_20261203
python3 -B opt-code/mls_v3/study.py report --work .contest/mls_v3/experiments/mls_v3_20261203
```

`bp_fe` 的覆盖对照、完整冷启动、历史热启动分别预算 12、12、40 个新候选。历史状态通过通用导入接口验证环境、操作及产物哈希，独立复评后仅用于热启动；冷启动不含历史网名或站点。七例按原始 baseline 的实例数由小到大运行，每例 12 候选，使用预先冻结的完整配置。失败重试不新增候选 ID。没有整轮墙钟上限。GRT 串行、8 线程，官方最多并发 2 个、各 32 线程。baseline 两次测量；各臂入选方案额外两次独立复评，边界收益追加测量，失败回退。所有实验任务完成才标记 study completed。

`study.json` 记录阶段、环境、配置和代码版本；各 `cases/<case>/<arm>/search.json` 记录父状态、操作、预测、GRT、官方样本、耗时与发布哈希。每批原子保存，恢复时核对环境、操作身份、提交及官方报告哈希。任务超时从各例 baseline 实测时间校准，首个 baseline 使用输入规模放大的保守估计。工作进程每分钟更新心跳，任务每 30 秒更新 PID/start identity、日志及容器归属。仅压缩本轮已完成官方任务的可再生中间产物，保留最终 ODB/SPEF/SDC、提交、官方报告和诊断。

恢复时先验证并跳过已完成阶段，保持其 checkpoint 哈希；当前错误移入既有失败历史，运行状态清除旧错误。源码版本更新后，未完成 GRT 的失败候选使用原 ID 重试，旧尝试保留在 `previous_grt_attempts`；每次 GRT 使用唯一日志路径，避免覆盖前一版本的失败日志。若标准构建仅因仓库提交元数据更新而重新生成二进制，也须记录依赖变更并验证其产物，不能直接绕过固定环境检查。

后台监控使用用户授权的显式会话 ID：

```bash
python3 -B opt-code/mls_v3/monitor.py install --work .contest/mls_v3/experiments/mls_v3_20261203 --session "$CODEX_THREAD_ID"
# 在后台启动 bootstrap；它等当前 IDE turn 结束后才续接同一会话做诊断
python3 -B opt-code/mls_v3/monitor.py bootstrap --work .contest/mls_v3/experiments/mls_v3_20261203
python3 -B opt-code/mls_v3/monitor.py health --work .contest/mls_v3/experiments/mls_v3_20261203
```

带本轮标签的 cron 每 30 分钟执行 tick，重复安装保留原有时刻。安装时显式绑定当前会话并归档旧会话的自检记录。worker 仅要求实现验证通过，独立于模型会话运行；tick 也会启动尚未开始的实验。bootstrap 经 `codex exec --sandbox danger-full-access resume <SESSION_ID>` 验证状态读取、同会话 ID、最终输出及退出，明确设置 `approval_policy="never"`，与本工作区禁用沙箱和交互审批的授权一致，避免恢复旧会话时继承失效的 bwrap 沙箱。活跃 turn、monitor 锁或已有续接进程会阻止重复调用。正常诊断结束即退出，期间没有常驻模型会话。

IDE 持有会话写入锁时，`exec resume` 会报 `already has an active writer`；此时改用官方 `codex queue --thread <SESSION_ID> --message ...` 投递给原会话。`resume_queued.json` 保存队列回执，未收到原会话写入、包含匹配 session ID 与随机 nonce 的诊断确认前，不重复入队，也不把自检或最终结果送达标为成功。收到确认后，下一次 tick 更新投递状态。队列接受与模型实际完成诊断分别记录。

监控结合心跳、PID 身份、容器 CPU、日志、磁盘、校准超时判断健康；不会因日志不增长单独终止任务。临时故障最多重试两次，确定性错误交由同会话检查修复、运行相关验证后从 checkpoint 恢复；认证故障保留明确等待记录，实验仍独立运行。全部完成后生成报告并续接会话输出，收到最终送达标记后才移除本轮 cron。

官方非交互续接文档：<https://developers.openai.com/codex/noninteractive/>。

```bash
python3 -B -m unittest discover -s opt-code/mls_v3/tests -v
python3 -B opt-code/mls_v3/validate.py  # 需要已记录的真实 STA/候选预览及 v2 存档
```
