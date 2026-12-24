# OpenAction-Traffic (1.0) — Linux Docker 部署与评测指南

本目录提供与本地环境 **100% 物理等价（Eclipse SUMO `1.29.0` + Python `3.12`）** 的标准化 Docker 评测容器，可直接部署至 Google Cloud Compute Engine (GCP) 或任意 Linux 服务器并发运行多模型评测。

---

## 1. 推荐虚拟机配置

| 机型建议 | vCPU / 内存 | 建议并发 (`EPISODE_WORKERS × SIM_WORKERS`) | 单模型全量 1,098 局（`openaction-traffic/1.0`）预估耗时 |
|---|---|---|---|
| **`c2-standard-16`** 或 **`n2-standard-16`** *(推荐)* | 16 vCPU / 64 GB | `16 × 2` 或 `12 × 2` | **~2.5 – 3.5 小时** |
| **`e2-standard-8`** *(经济型)* | 8 vCPU / 32 GB | `8 × 2` | ~4.5 – 6 小时 |
| 磁盘 | ≥ 50 GB Standard/Balanced Persistent Disk | 足够容纳 4 个模型完整轨迹与日志 | — |
| 系统镜像 | **Ubuntu 22.04 / 24.04 LTS** 或 **Debian 12** (x86_64) | — | — |

---

## 2. 在虚拟机上安装 Docker（首次 1 分钟）

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
newgrp docker
docker --version && docker compose version
```

---

## 3. 上传并解压评测包（约 13 MB）

在本地终端上传（或通过云主机网页端 Upload）：
```powershell
gcloud compute scp openaction_traffic_gcp_bundle.tar.gz <VM_NAME>:~/ --zone=<ZONE>
```

在虚拟机上解压并配置 API 地址与密钥（**切勿将 `docker/.env` 提交至公开仓库**）：
```bash
tar -xzf openaction_traffic_gcp_bundle.tar.gz
cd openaction_traffic_gcp
cp docker/.env.example docker/.env
nano docker/.env    # 填入你的实际 OpenAI 兼容网关 EVAL_BASE_URL（如自定义中转地址/v1）与 EVAL_API_KEY
```

---

## 4. 构建镜像 & 运行 100% 自检（强烈建议先跑 `verify`）

```bash
# 构建镜像（约 1–2 分钟，拉取 python:3.12-slim + eclipse-sumo==1.29.0）
./docker/run_gcp.sh build

# 运行 11/11 零泄漏与元数据卫生审计 + 7/7 Workspace Harness 回归测试 + 全量调度预检
./docker/run_gcp.sh verify
```
看到 **`OVERALL: ALL PASS (11/11)`** 与 **`=== ALL 7 WORKSPACE HARNESS VERIFICATION SUITES PASSED ===`** 即表示环境完全就绪。

---

## 5. 后台运行评测（支持断点续跑 & SSH 断开不中断）

所有评测结果自动挂载持久化到宿主机 `./gcp_runs/` 与 `./gcp_results/`，重跑同一命令会自动跳过已完成单元格：

```bash
# 1) 启动单模型全量评测（90 图，1,098 唯一局 = 1,008 主矩阵 + 54 Thinking×Context 协同 + 36 KB L1/L2/L3 梯度）
./docker/run_gcp.sh eval DeepSeek-V4.1-Flash 12 2 all
./docker/run_gcp.sh eval qwen3.8-flash 12 2 all
./docker/run_gcp.sh eval glm-5.3-flash 12 2 all
./docker/run_gcp.sh eval gpt-6.2-sol 8 2 all

# 也可分阶段运行（自动复用已完成单元格）：
#   ./docker/run_gcp.sh eval DeepSeek-V4.1-Flash 12 2 main     # 仅跑 1,008 局主矩阵
#   ./docker/run_gcp.sh eval DeepSeek-V4.1-Flash 8 2 synergy   # 补跑 T2C + T3B 专题

# 2) 查看运行状态与最新汇总表
./docker/run_gcp.sh status

# 3) 实时跟踪某个模型日志（Ctrl+C 退出查看，不影响后台容器继续跑）
docker logs -f oa_deepseek-v4.1-flash
```

---

## 6. 打包回传精简结果（几 MB，不含大体积临时仿真目录）

```bash
./docker/run_gcp.sh export
```
随后在本地使用 `gcloud compute scp` 下载生成的 `openaction_gcp_results_*.tar.gz` 即可直接通过 `compute_paper_stats.py` 汇总论文表格。

---

## 7. 安全与复现保障要点
- **精确物理对齐**：容器固定安装官方 `eclipse-sumo==1.29.0`、`traci==1.29.0`、`sumolib==1.29.0`；
- **非 root 强隔离**：容器以 UID `1000`（`runner`）运行，由 Linux 内核强制执行 `<workspace>/inputs/*` 的 `0400` 只读权限锁；
- **防孤儿进程**：入口使用 `tini` + `pids_limit: 512` + POSIX `os.killpg` 进程组超时强杀。
