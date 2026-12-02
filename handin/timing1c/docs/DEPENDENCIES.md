# 运行与构建依赖

本包针对 x86-64 Linux 官方 `gaocr/3dbench-contest:20260914` 容器。
本机实际核验的镜像 ID 为：
`sha256:8a864301a76c7af524872704eec3e2b418d07149d59ce7400f9b56475676a28f`。
镜像内为 Ubuntu 24.04、Python 3.12、Tcl 8.6。相同标签不保证相同内容。
该 ID 与历史 timing1c 文档中的两个 ID 不同，因此历史性能需要当前环境复评。

运行需要 Bash、GNU Make、Python 3 标准库、coreutils/awk/sed，以及匹配的
OpenROAD 动态库。`check_dependencies.sh` 检查工具和所有 ELF 链接依赖；
实际 `ldd` 清单保存在本文件同目录 `ldd.txt`。

动态依赖包括 libtcl8.6、libpython3.12、libstdc++、libgomp、libyaml-cpp、
OR-Tools 9、Abseil、protobuf、RE2、CBC/CLP、HiGHS、SCIP 及其传递依赖。
这些库由官方镜像的 `/lib`、`/usr/lib`、`/opt/or-tools/lib` 提供，不依赖主机 Conda。
未复制主机库，没有 pip/apt 安装步骤，不需要 GPU、网络、API key。
官方输入包提供 Nangate45_3D LEF/Liberty/RC 以及各 case 的 DEF/SDC/config。

源码重新编译需要官方镜像中的 CMake、GCC/G++、Make、SWIG、Boost 1.89
及该 OpenROAD 版本的开发依赖。完整 OpenROAD 源码随包提供，保留第三方许可证。
OpenROAD base 为 `305d3ba2ddfd00591924cc586ad408179f566afe`；覆盖层为原
`timing1c` 仓库版本，未混入 v2 资源导出接口。

提交平台的实际基础镜像、Docker 构建权限、入口约定和库版本尚未拿到。
因此“在本机官方镜像中依赖齐全”不等于“已验证终测环境兼容”。若终测使用其他环境，
必须按其示例重新核对并重编译/打包库，不能直接上传这个动态链接二进制。
