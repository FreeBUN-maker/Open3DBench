# timing1c 历史最好 bp_fe 结果复现包

**状态：已整理的复现材料，尚不能确认为可直接上传的终测包。**
缺少 [FINAL] 资源下载中的提交示例/入口协议；冻结配置只验证 bp_fe，
不满足赛题要求的八个公开用例全部跑通。正式上传前应解决这两项。

## 内容

- `run.sh`：官方容器内入口，无需 Git 或容器内 Docker。
- `run_docker.sh`：本地 Docker 启动入口。
- `bin/openroad.real`：从随包源码重新编译的 x86-64 OpenROAD。
- `bin/openroad`：最多 32 线程的启动包装，供所有 OpenROAD 子进程使用。
- `source/OpenROAD-GRT/`、`source/algorithms/`：原始算法及 GRT 覆盖层。
- `source/scripts/`：原仓库原始实验脚本，作为来源备份；本包实际运行使用顶层入口。
- `source/openroad-full-source.tar.gz`：包含第三方许可的完整匹配 OpenROAD 源码。
- `runtime/flow/`：官方 Open3DBench 的必要流程文件及对应 GRT 脚本。
- `build.sh`：在官方镜像中离线重新编译；不访问网络、不安装软件包。
- `check_dependencies.sh`、`docs/DEPENDENCIES.md`：依赖检查与环境说明。
- `docs/ALGORITHM.md`：算法说明；尚未按未提供的终测文档模板排版。
- `licenses/`：第三方许可；源文件内的原有版权声明完整保留。

## 本地运行

主机准备 Docker 和官方输入包，输入不包含在本包中。

```bash
./run_docker.sh bp_fe /absolute/path/open3dbench_8cases_post_hbt_input_20260724 /absolute/path/new-output
```

容器内可直接运行：

```bash
./run.sh bp_fe /inputs /output
```

输出目录必须为空。`5_1_grt.odb` 和 `route.guide` 写在输出目录根部。
使用标准 MLS 命名，不需要 mls_net_map.json；`.work/` 与日志用于本地复核。
不要把整个 `.work/` 当作 GRT 提交产物。官方 evaluate 仅接收 ODB 所在目录。
这个三参数接口是本包复现接口，不是已核实的 [FINAL] 平台接口。

在已有官方 Open3DBench 环境中，按官方方式评估输出：

```bash
contest evaluate bp_fe /inputs /output /reports
```

完整 DRT/STA 是官方评估步骤；run.sh 只执行算法和 GRT。

## 重编译

在已载入官方镜像的容器内，使用新目录：

```bash
./build.sh /tmp/timing1c-build 16
```

结果为 `/tmp/timing1c-build/build/bin/openroad`。将其复制到
`bin/openroad.real` 后即可使用本目录的运行入口：

```bash
cp /tmp/timing1c-build/build/bin/openroad bin/openroad.real
```

Git 仓库仅保存源码覆盖层、脚本、文档和指标摘要，不跟踪压缩包、编译程序、
原始运行目录或打包校验清单。未提供 `source/openroad-full-source.tar.gz` 时，
`build.sh` 自动使用官方镜像中的 `/opt/contest/openroad-base`，核对固定底座版本
`305d3ba2ddfd00591924cc586ad408179f566afe` 后叠加本目录的源码。
完整归档若已在本地存在，仍优先使用归档。第三方编译器、开发头文件与库由
已核验的官方镜像提供。历史归档内容说明及哈希记录用于追溯当时的复现包；
它们不表示新克隆中包含这些生成文件，也不保证重新构建后二进制逐字节相同。

## 使用限制

保持历史参数 `TMLS_MAX_NETS=1`、`TMLS_TARGET_NET=net1388`。
不能将 bp_fe 历史收益推广到其他用例，也不能按当前目录推断终测系统支持 Docker
或同样的入口参数。本包尚未满足全部用例验证和 FINAL 入口核对要求。
