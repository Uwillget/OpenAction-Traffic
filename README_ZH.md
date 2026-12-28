# OpenAction-Traffic (1.0) — 中文评测与使用指南

[English (README.md)](README.md) | 简体中文 | [协作者与 AI Agent 图文手册（6×15 场景全览）](docs/COLLABORATOR_EVAL_GUIDE_ZH.md) | [Linux / GCP 云服务器部署指南](docker/README_GCP.md)

---

## 1. 基准简介

**OpenAction-Traffic** 是一个面向真实城市道路网、开放工作区动作空间的交通管控策略持续优化评测基准（基于 **Eclipse SUMO 1.29.0**）。

被测大模型（LLM Agent）在每一局任务中进入独立隔离的工作区目录（`<workspace>/`），拥有以下真实工程权限与严密红线：
- **只读公开输入（`inputs/`，裁判端 SHA-256 防篡改校验）**：路网、初始信号配时、车辆出行需求 XML 及当前基线脚本 `starting_strategy.py`；
- **开放探索与感知**：可直接调用 Python、原生 `sumo`、`netconvert`，支持在 `submission/extra.add.xml` 中自主布设 10 类被动检测器（如 E1/E2/E3、`edgeData`、`laneData`），并在校准仿真输出目录 `cal_out/` 中读取完整的逐车 `tripinfo`、全局统计与自定义检测器数据；
- **开放静态与在线动作空间**：支持提交重构路网 `network.net.xml`、配时方案 `tll.xml`、合规路径分配 `routes.rou.xml` 及在线 TraCI 控制器 `controller.py`（通过 `SafeTraCIProxy` 注入）；
- **黑盒防作弊裁判（`workspace_judge.py`）**：严格执行双向断面总车道容量守恒、起终点（OD）与发车时刻不变、外生事故/外生下游瓶颈不可篡改等物理红线，并在 **8 个未见留出随机种子（Held-out Seeds）** 上进行终局打分。

### 核心规模指标
- **90 个真实城市 OSM/SUMO 路网案例**，覆盖欧洲、北美、东亚 **17 座城市**（`train_kb` 知识库源域 2 城 18 例；`test_eval` 零重叠未见测试域 15 城 72 例）；
- **6 类典型交通管控场景（`S1`–`S6`）**，每类 15 个路网；
- **3 类受控退化起点**（`S0_comp` 关键机制缺失、`S0_dom` 离散路径/相位域错配、`S0_param` 连续参数失调）= **270 个盲槽任务**（`slot1`–`slot3`）；
- **匿名脱敏题号（`Case_01`–`Case_90`）**：确定性哈希打散，模型可见标题与题面简报完全隐藏场景代号与策略关键词；
- **2,160 粒全局两两互斥仿真种子**（每例 `8` 校准 + `8` 验证 + `8` 留出种子）。

### 新增：Tier 2 区域级真实场控复合套件（`regional_v2` / `OpenAction-Regional`）
- **18 个真实城市 4–6 路口区域复合路网**（11 座城市横跨欧/北美/东亚：`train_kb` 3 题来自卢森堡，`test_eval` 15 题来自 10 座严格未见城市，0 城市重合、同城 0 路口重合），覆盖 **R1（5-TLS 借道动态干线）**、**R2（6-TLS 盲发多点事故格网）**、**R3（4-TLS 三进口潮汐可变车道枢纽）**；
- **真实场控工程约束**：统一 **36 次仿真配额**（禁止原生 `sumo` 刷屏，离线 `netconvert` 免费）、$K \le 6$ 实体传感器上限、禁用全知 `tripinfo`/全网 TraCI 与离线 `routes.rou.xml`、2 个匿名历史校准日 + 8 个跨天非平稳未见运行日；
- **一键运行**：`./docker/run_gcp.sh verify-regional` 与 `./docker/run_gcp.sh eval-regional <MODEL> 8 2 regional_min none`（支持 `regional_c11` 15 局 / `regional_frontier` 30 局 / `regional_min` 45 局 / `regional_2x2` 90 局 / `all` 228 局；详见 [协作者与 AI Agent 评测手册](docs/COLLABORATOR_EVAL_GUIDE_ZH.md)）。

---

## 2. 评测赛道与标准实验矩阵（单模型去重后 `1,098` 局）

| 赛道 | 评测科学问题 | 覆盖范围与实验设置 | 逻辑单元数 |
| :--- | :--- | :--- | :---: |
| **T1** | 2×2 契约与策略先验掩码诊断 | 90 图 × `{C11, C10, C01, C00}`，`full_context`，`S0_comp`，`T=30` | 360 |
| **T1B** | 三类退化起点恢复难度对比 | 18 分层未见图 × `{S0_comp, S0_dom, S0_param}`，`C11` | 54 |
| **T2** | 长程上下文管理机制对比（`16k` 预算） | 90 图 × `{full_context, sliding_window, compaction, offloading, clm}`，`C11` | 450 |
| **T2B** | 全盲掩码（`C00`）下的上下文稳健性 | 18 分层未见图 × `{full_context, clm, clm_psc}`，`C00`，`16k` | 54 |
| **T3** | 跨城领域知识注入 × 持久化结构上下文 | 72 未见测试图 × `{clm, clm_psc}` × `{无 KB, 跨城 KB-L2}`，`C11` | 288 |
| **T2C** | 思考强度 × 结构化上下文协同效应 | 18 分层未见图 × `{eff=none, eff=medium}` × `{full_context, clm_psc@32k}` | 72 |
| **T3B** | 知识抽象层级梯度消融（`L1/L2/L3`） | 18 分层未见图 × `{无 KB, KB-L1, KB-L2, KB-L3}`，`clm_psc@16k` | 72 |
| **合计** | **全量评测（`--tracks all`，跨赛道自动去重复用）** | **自动复用 252 个跨赛道重叠单元** | **1,350（唯一 `1,098` 局）** |

每局运行固定 `--max-steps 30 --checkpoint-steps 10,20`，单次运行同时产出 `@10 / @20 / @30` 三档步数预算得分曲线。

---

## 3. 快速安装与零成本完整性自检

### 方式一：Docker 容器运行（推荐，100% 跨平台物理一致）

```bash
# 1. 复制环境变量配置并填入 OpenAI 兼容 API 地址与密钥
cp docker/.env.example docker/.env
nano docker/.env    # 配置 EVAL_BASE_URL 与 EVAL_API_KEY

# 2. 构建评测镜像（Python 3.12 + Eclipse SUMO 1.29.0）
./docker/run_gcp.sh build

# 3. 运行 11/11 零泄漏审计 + 7/7 工作区与防作弊单元测试（零 API 消耗）
./docker/run_gcp.sh verify
```

### 方式二：本地原生 Python 环境（Python 3.10–3.12）

```bash
pip install -r requirements.txt
python traffic_opt/eval_harness/audit_zero_leakage.py
python traffic_opt/eval_harness/verify_workspace_harness.py
python traffic_opt/eval_harness/run_full_benchmark.py --model gpt-4.1 --tracks all --dry-run
```

---

## 4. 如何评测任意大模型

本基准支持所有兼容 **OpenAI Chat Completions 接口** 的模型服务端点。所有评测命令均支持**断点续跑**（中断后重跑同一命令会自动跳过已完成的单元格）。

### 4.1 使用 Docker 后台并发运行全量评测

```bash
# 后台启动单模型全量 1,098 局评测（12 个并发局进程 x 每局 2 个 SUMO 种子并发）
./docker/run_gcp.sh eval <MODEL_NAME> 12 2 all

# 也可按需分批运行：
#   ./docker/run_gcp.sh eval <MODEL_NAME> 12 2 main     # 仅跑 1,008 局核心主矩阵（T1..T3）
#   ./docker/run_gcp.sh eval <MODEL_NAME> 8 2 synergy   # 仅跑 90 局协同与知识梯度消融（T2C + T3B）

# 查看运行容器状态与实时汇总表
./docker/run_gcp.sh status

# 跟踪指定模型的实时日志（Ctrl+C 退出日志查看，后台容器继续运行）
docker logs -f oa_<model_slug>

# 导出轻量级评测结果归档包（自动剔除大体积临时仿真目录）
./docker/run_gcp.sh export
```

### 4.2 直接通过 Python CLI 运行（含 6 局冒烟测试与自定义单价）

```bash
export EVAL_BASE_URL="https://api.openai.com/v1"
export EVAL_API_KEY="sk-..."

# 1. 正式开跑前先跑 6 局跨场景冒烟检查（约 2-3 分钟，验证 API 连通性与缓存命中）
python traffic_opt/eval_harness/run_full_benchmark.py \
    --model <MODEL_NAME> \
    --tracks main \
    --sanity-limit 6 \
    --episode-workers 6 \
    --sim-workers 2

# 2. 启动全量 1,098 局评测（可通过 --price-in / --price-out 指定每百万 Token 美元单价）
python traffic_opt/eval_harness/run_full_benchmark.py \
    --model <MODEL_NAME> \
    --tracks all \
    --max-steps 30 \
    --checkpoint-steps 10,20 \
    --context-budget 16000 \
    --synergy-budget 32000 \
    --kb-tier L2 \
    --episode-workers 12 \
    --sim-workers 2
```

### 4.3 结果目录与统计显著性检验

评测输出保存在 `traffic_opt/work/workspace_eval_runs/<run_name>/`（Docker 下挂载为 `./gcp_runs/<run_name>/`）：
- `tables_summary.md` / `tables_summary.json`：各赛道实时聚合指标表（`Score`、归一化恢复率 `Rec%`、`Pass%`、零安全事故率 `Safe0%`、`@10/@20/@30`、缓存命中率、总花费与性价比 `Gain+/$`）；
- `cells/.../rep_01/episode_summary.json` 与 `steps/step_*.json`：每局完整终局评分与逐步交互轨迹。

评测完成后，可运行零重跑统计分析脚本生成配对 Wilcoxon 符号秩检验、10,000 次配对 Bootstrap 95% 置信区间、城市宏平均与目标权重敏感性分析报告：

```bash
python traffic_opt/eval_harness/compute_paper_stats.py \
    --run-dir traffic_opt/work/workspace_eval_runs/<run_name> \
    --out-dir traffic_opt/results/<model_slug>_stats
```
