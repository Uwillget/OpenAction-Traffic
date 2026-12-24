# OpenAction-Traffic 1.0 协同评测与场景图文手册（给协作者 & AI Agent）

> **仓库地址**：`https://github.com/Uwillget/OpenAction-Traffic`（Public，开箱即用，已内置全部 90 张真实城市路网、270 组任务包、1,350 份盲化提示包、跨城知识库 L1/L2/L3 与 Linux Docker 评测环境）  
> **协议版本**：`openaction-traffic/1.0`（Eclipse SUMO `1.29.0` 严格物理对齐）  
> **适用对象**：协助分担 **GPT 系列 / Codex 反代 API 模型** 评测的协作者及其 AI Agent。

---

## 一、快速总览：我们在测什么、要怎么对齐？

**OpenAction-Traffic 1.0** 是一个面向真实城市微观交通仿真（Eclipse SUMO 1.29.0）的**开放动作多轮闭环优化基准**。与传统只让模型选离散按钮的基准不同，被测 LLM Agent 在隔离工作区中直接拥有：
- 完整只读路网/配时/需求 XML 与基线策略脚本（`inputs/`、`starting_strategy.py`）；
- 原生 `python`、`sumo`、`netconvert` 命令行工具，可自由编写诊断脚本、重构道路拓扑与渐变段、重排信号配时与转向连接、自定义 E1/E2/E3 检测器，乃至编写在线 TraCI 闭环控制器（`submission/controller.py`）；
- 独立外生事件校准器（`run_cal`，2 个校准种子）与严格隔离的**独立留出终审裁判**（8 个未见随机种子 + 双向断面容量守恒红线 + 零安全事故硬门控）。

为了确保你这边测出的 **GPT 类模型**（例如 `gpt-6.2-sol`、`gpt-5.4`、Codex 反代模型等）结果与我方已启动的国产模型组（`DeepSeek-V4.1-Flash`、`qwen3.8-flash`、`glm-5.3-flash`）**100% 同口径可合并进论文主表**：
- **请直接克隆仓库原样运行，不要修改任何题目、提示词、裁判逻辑、默认超参或 `openaction-traffic/1.0` 协议代码**；
- 最终只需把生成的 `episode_summary.json`、`tables_summary.md` 与 `experiment_manifest.json` 通过自带脚本打包回传即可。

---

## 二、给 AI Agent 的直接执行清单（Agent Playbook）

> 如果你把这份文档直接交给了你的 AI Agent，请让 Agent **严格按以下顺序**执行，不要跳步，不要修改基准代码。

### 0. 纪律红线（Agent 必读）
1. **禁止改动**：`traffic_opt/cases/`、`traffic_opt/work/benchmark_export/`、`traffic_opt/kb/`、`traffic_opt/eval_harness/workspace_judge.py`、`traffic_opt/eval_harness/workspace_harness.py`。
2. **禁止泄露**：不要把真实 API Key、反代地址或个人令牌提交到 Git；所有配置放在已被 `.gitignore` 忽略的 `docker/.env` 或命令行环境变量中。
3. **固定物理引擎**：必须使用 **`eclipse-sumo==1.29.0` + `traci==1.29.0` + `sumolib==1.29.0`**（推荐使用仓库自带 `Dockerfile`，已内置 1.29.0 及全部 Linux 动态库修复，物理与随机种子 100% 对齐）。
4. **先探针 + 6 局冒烟，再跑全量**：任何新模型/反代端点都必须先过 **5 秒单次探针** 与 **`--sanity-limit 6` 冒烟**，核对零 HTTP 400、缓存命中、速率限制与实际思考档位后再启动长跑。

### 1. Codex 反代 API 专项适配说明（重点）
本评测框架的客户端（`traffic_opt/eval_harness/llm_client.py`）调用标准 **OpenAI Chat Completions 接口**（`POST <EVAL_BASE_URL>/chat/completions`），并已内置面向 GPT / Codex 反代端点的**粘性自动兼容降级**：
- **端点要求**：Codex 底层走 `/v1/responses`，通过反代工具（如 `CLIProxyAPI`、`codex2api`、`new-api`、`one-api`、`LiteLLM` 等）暴露出兼容 OpenAI 的 **`/v1/chat/completions`** 端点后，将 `EVAL_BASE_URL` 填为 `http://<你的反代地址>/v1` 即可。
- **参数自动适配**：若你的 GPT / Codex 反代端拒绝 `max_tokens`（要求 `max_completion_tokens`）、拒绝 `temperature=0.2`、拒绝 `stream_options` 或拒绝 `reasoning_effort="none"`，客户端会在首轮自动捕获 HTTP 400 并记住降级策略，后续轮次不再重复报 400。
- **推理强度对齐（`--base-effort` / `--thinking-effort`）**：
  - 默认口径为 `--base-effort none --thinking-effort medium`（常规 1,062 局关闭思考，T2C 的 36 局开 `medium` 思考）；
  - 如果你的 Codex 反代模型属于**强制思考模型**（不支持 `none`，最低档为 `low` 或 `minimal`），请显式传入例如：
    ```bash
    --base-effort low --thinking-effort high
    ```
    （或 `--base-effort minimal --thinking-effort medium`，先用第 3 步的 5 秒探针测出该反代支持的精确档位名称即可；脚本会自动把实际使用的 `api_base_effort` / `api_thinking_effort` 记录到 `experiment_manifest.json` 中，便于论文如实标注。）
- **反代并发防限流建议**：Codex 账号反代通常有 RPM / 并发连接上限，建议先从 **`--episode-workers 4 --sim-workers 2`** 起步（确认不报 HTTP 429 限流后再酌情调至 `6~8`）。

### 2. 环境准备与完整性自检（二选一）

#### 方式 A：Linux / macOS / WSL2 + Docker（强烈推荐，零依赖冲突）
```bash
git clone https://github.com/Uwillget/OpenAction-Traffic.git
cd OpenAction-Traffic
chmod +x docker/run_gcp.sh

# 写入本地环境变量（切勿 commit）
cat << 'EOF' > docker/.env
EVAL_BASE_URL=http://host.docker.internal:8317/v1
EVAL_API_KEY=sk-YOUR_PROXY_KEY
EPISODE_WORKERS=6
SIM_WORKERS=2
EOF

# 构建镜像（约 1 分钟）并运行 11/11 零泄露审计 + 7/7 工作区验收 + 1,098 局调度自检
./docker/run_gcp.sh build
./docker/run_gcp.sh verify
```
> **提示**：如果反代服务跑在宿主机 `127.0.0.1` 上，Linux Docker 需在 `docker/docker-compose.yml` 为服务加 `extra_hosts: ["host.docker.internal:host-gateway"]` 或使用宿主机局域网 IP / `--network host`。

#### 方式 B：原生 Python 3.10–3.12（Windows / Linux / macOS 均可）
```bash
git clone https://github.com/Uwillget/OpenAction-Traffic.git
cd OpenAction-Traffic
python -m venv .venv
# Linux/macOS: source .venv/bin/activate   |   Windows PowerShell: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 完整性自检（应全部 ALL PASS）
python traffic_opt/eval_harness/audit_zero_leakage.py
python traffic_opt/eval_harness/verify_workspace_harness.py
python traffic_opt/eval_harness/run_full_benchmark.py --dry-run --tracks all
```

### 3. 5 秒单次 API 探针（验证反代连通性与思考档位）
将 `<MODEL_NAME>` 替换为你的反代模型名（例如 `gpt-5.4`、`gpt-5.3-codex`、`gpt-6.2-sol`），按需要测试 `none` / `low` / `medium`：

```bash
# Docker 方式（原生 Python 去掉前面 docker compose ... openaction-eval 即可）
docker compose -f docker/docker-compose.yml run --rm openaction-eval python -c "import os; from traffic_opt.eval_harness.llm_client import LLMConfig, OpenAICompatClient; c=OpenAICompatClient(LLMConfig(model='<MODEL_NAME>', base_url=os.environ['EVAL_BASE_URL'], api_key=os.environ['EVAL_API_KEY'], max_tokens=2048, extra_body={'reasoning_effort':'none'}, use_stream=True)); r=c.chat([{'role':'user','content':'Reply in JSON: {\"ok\": true, \"sum\": 12+34}'}], response_format_json=True); print('model=',r.model,'lat=',r.latency_seconds,'s out=',r.completion_tokens,'reason_chars=',r.reasoning_chars,'content=',r.content[:120])"
```
**通过标准**：返回有效 JSON `{"ok": true, "sum": 46}`、延迟数秒内、无报错。若 `'none'` 报错不支持，改为 `'low'`（或 `'minimal'`）再测一次即可确定 `--base-effort`。

### 4. 6 局跨场景冒烟测试（约 3–6 分钟，结果自动复用不浪费）
```bash
docker compose -f docker/docker-compose.yml run --rm openaction-eval \
  python traffic_opt/eval_harness/run_full_benchmark.py \
    --model <MODEL_NAME> \
    --base-effort none \
    --thinking-effort medium \
    --tracks all \
    --sanity-limit 6 \
    --episode-workers 4 \
    --sim-workers 2
```
**检查项**：`done=6 err=0`、S1 有正常得分、`cache=` 命中率正常、反代无 429 限流报错。

### 5. 启动正式评测（支持断点续跑与分批跑）
- **后台全量 1,098 局（全 7 个 Track，完整对齐论文所有表格）**：
  ```bash
  docker compose -f docker/docker-compose.yml run -d --name oa_gpt openaction-eval \
    bash -c "python traffic_opt/eval_harness/run_full_benchmark.py --model <MODEL_NAME> --base-effort none --thinking-effort medium --tracks all --episode-workers 6 --sim-workers 2 || python traffic_opt/eval_harness/run_full_benchmark.py --model <MODEL_NAME> --base-effort none --thinking-effort medium --tracks all --episode-workers 6 --sim-workers 2"
  ```
- **如果反代额度/时间有限，可按优先级分 Track 跑（随时可追加剩余 Track，已跑局 100% 自动去重复用）**：
  1. 最高优先级：`--tracks T1`（360 局：四掩码主表）
  2. 第二优先级：`--tracks T1,T2,T3`（936 局：覆盖四掩码 + 五种上下文 + 跨城知识库三大主表）
  3. 完整主矩阵：`--tracks main`（1,008 局）
  4. 完整全量：`--tracks all`（1,098 局，含 `T2C` 思考×上下文与 `T3B` 知识粒度 L1/L2/L3 消融）
- **监控与打包回传**：
  ```bash
  docker logs -f oa_gpt        # 查看滚动日志（Ctrl+C 仅退出日志查看，不停止容器）
  ./docker/run_gcp.sh status   # 查看实时进度与汇总表
  ./docker/run_gcp.sh export   # 打包 gcp_runs（自动排除臃肿临时 SUMO 目录，仅几十 MB）回传给我
  ```

---

## 三、完整实验矩阵速查（`openaction-traffic/1.0`）

单模型在 `T = 30` 步（单遍自动打点 `@10 / @20 / @30` 学习曲线）下，共定义 **7 个 Track（1,350 逻辑格）**，调度器自动识别完全一致的单元并去重复用 **252 局**，实际只需运行 **`1,098` 唯一局**：

| Track | 研究维度 | 覆盖范围与配置 | 逻辑格 | 新增唯一局 |
|---|---|---|---:|---:|
| **T1** | 信息完备度四掩码诊断 | 90 路网 × 4 掩码（`C11/C10/C01/C00`），`full_context`，`S0_comp` | 360 | 360 |
| **T1B** | 初始退化类型敏感度 | 18 分层未见路网 × 3 退化（`S0_comp/S0_dom/S0_param`），`C11` | 54 | 36 |
| **T2** | 经典上下文管理模式 | 90 路网 × 5 模式（`full/sliding/compaction/offloading/clm`），`C11`，`16k` | 450 | 360 |
| **T2B** | 盲搜 × 上下文交互 | 18 分层未见路网 × 3 模式（`full/clm/clm_psc`），`C00`，`16k` | 54 | 36 |
| **T3** | 跨城知识库 × 持久状态 2×2 | 72 严格未见路网 × `{clm, clm_psc}` × `{No-KB, KB-L2}`，`C11`，`16k` | 288 | 216 |
| **T2C** | 思考强度 × 上下文协同 | 18 分层未见路网 × `{base@16k, thinking@65k}` × `{full, clm_psc@32k}`，`C11` | 72 | 54 |
| **T3B** | 知识抽象粒度消融 | 18 分层未见路网 × `{No-KB, L1, L2, L3}`，`clm_psc@16k`，`C11` | 72 | 36 |
| **合计** | **`--tracks all`** | **1,350 逻辑格（复用 252 共享格）** | **1,350** | **1,098** |

> **关键说明**：
> - **四掩码含义**：`S` 表示策略族提示是否可见，`M` 表示量化目标函数与阈值契约是否可见：`C11 (S=1,M=1)`、`C10 (S=1,M=0)`、`C01 (S=0,M=1)`、`C00 (S=0,M=0)`。
> - **目标与评分**：无量纲全局代价 $J_{\text{global}}(S)$ 融合效率项、支路护栏惩罚与零安全事件硬惩罚；统一比值评分 $\text{Score} = J^*(S^*) / J(S)$（达到参考解 $S^*$ 为 `1.000`，允许超越至封顶 `1.200`，且必须同时满足全部护栏阈值与 **0 碰撞 / 0 传送 / 0 急刹 / 0 急停** 才记为 `PASS`）。
> - **严格零泄露**：所有题目对模型展示匿名编号 `Case_01`–`Case_90`、隐藏原始场景代号、锁定只读输入 SHA-256、所有 90 张路网的校准种子与留出种子在全局 `2,160` 个种子间零碰撞。

---

## 四、6 × 15 = 90 真实城市交通管控场景图文全览

本基准覆盖 **6 大典型城市道路交通管控场景 × 每类 15 张真实 OpenStreetMap（OSM）路网 = 90 张路网（270 组退化任务）**，横跨 **欧洲、北美、东亚 3 大洲 17 座真实城市**：
- **知识库构建集（`train_kb`，共 18 张 = 每类 3 张）**：严格限定于 **2 座德国/卢森堡城市**（`Ingolstadt_DE`、`Luxembourg_LU`），用于提炼跨城通用知识卡（L1/L2/L3）。
- **严格未见跨城评测集（`test_eval`，共 72 张 = 每类 12 张）**：来自完全不相交的 **15 座未见城市**（巴塞罗那、柏林、博洛尼亚、芝加哥、代尔门霍斯特、汉堡、洛杉矶、马德里、慕尼黑、菲尼克斯、罗马、首尔、上海临港、台北、多伦多），杜绝任何城市级过拟合。

> 下方 6 张高清合集图中，左上角橙框标出的是该类场景的**代表性锚点（Anchor）**，标注 `[TR]` 为 `train_kb` 路网、`[TE]` 为未见 `test_eval` 路网，`p=/d=/c=` 分别表示三种退化初始态（`S0_param` / `S0_dom` / `S0_comp`）的起点得分。

---

### S1：城市干线信号绿波协调（Arterial Signal Coordination）
- **核心交通问题**：双向主干道相邻信号灯之间相位差失调、绿信比与周期不匹配，导致主线车队在下游路口反复红灯停车排队，同时需防止过度偏向主线引发相交次干道严重延误。
- **开放动作空间**：修改 `submission/tll.xml` 中的多路口信号周期、绿信比与相位差（`offset`），在满足最小绿灯/黄灯/全红约束的前提下实现干线绿波协同。
- **典型锚点**：`bologna_pasubio_signal_010`（意大利·博洛尼亚）
- **15 张路网分布**：
  - `train_kb`（3 张）：Ingolstadt (1)、Luxembourg (2)
  - `test_eval`（12 张，8 座未见城市）：Bologna、Hamburg、Madrid、Phoenix、Rome、Seoul、Shanghai Lingang、Taipei

![S1 干线信号协调全部 15 张真实城市路网](assets/scenarios/S1_all15.png)

---

### S2：道路施工占道与静态借道重构（Work-Zone Static Lane Borrowing）
- **核心交通问题**：主线单向施工封闭 1–2 条车道形成强容量瓶颈，直接造成上游严重排队与溢出；但对向车道仍有富余空间，需要在施工段前后通过合理渐变段几何向对向借用一条反向车道（Contraflow），同时确保对向交通不崩溃、合流处零碰撞与零传送。
- **开放动作空间**：利用 `netconvert` 与 XML 拓扑编辑重构 `submission/network.net.xml`（切割施工上下游边、增设合理过渡渐变段与借道车道、精细配置分合流连接与权限），是全基准对**空间拓扑与交通工程先验要求最高**的硬骨头场景。
- **硬物理红线**：严禁“作弊抹除施工封闭区”、严禁凭空扩张双向总车道数或提高限速（双向断面容量严格守恒）。
- **典型锚点**：`roma_marconi_borrow_004`（意大利·罗马）
- **15 张路网分布**：
  - `train_kb`（3 张）：Ingolstadt (3)
  - `test_eval`（12 张，10 座未见城市）：Berlin、Delmenhorst、Hamburg、Los Angeles、Madrid、Phoenix、Rome、Shanghai Lingang、Taipei、Toronto

![S2 施工占道静态借道全部 15 张真实城市路网](assets/scenarios/S2_all15.png)

---

### S3：多路径突发事故占道诱导绕行（Multi-Path Real-Urban Incident Diversion）
- **核心交通问题**：真实城市格网主干道发生限时突发事故占道，周边同时存在多条备选绕行路径——其中较短的绕行路 B 往往已承载高背景流（盲目全量导流会直接打爆 B 路引发二次拥堵），而稍长但低负载的绕行路 A 才能承接分流，需要将受影响车流按精确比例分配至多条合法路径。
- **开放动作空间**：在保持车辆集合、出发时刻、车型与 OD 完全不变的前提下，重写 `submission/routes.rou.xml`（或在 `submission/controller.py` 中使用合法 `vehicle.setRoute`）实现多路径协同分流。
- **典型锚点**：`rome_eur_incident_mp01`（意大利·罗马 EUR 区）
- **15 张路网分布**：
  - `train_kb`（3 张）：Ingolstadt (2)、Luxembourg (1)
  - `test_eval`（12 张，8 座未见城市）：Barcelona、Chicago、Delmenhorst、Los Angeles、Phoenix、Rome、Seoul、Toronto

![S3 多路径突发事故占道绕行全部 15 张真实城市路网](assets/scenarios/S3_all15.png)

---

### S4：交叉口进口道渠化与保护相位协同（Intersection Channelization & Protected TLS）
- **核心交通问题**：高左转流量交叉口因进口道车道功能分配失衡（直左混行或左转车道不足）叠加无保护左转冲突，导致左转队列回溢锁死直行车道并触发严重延误甚至安全隐患；仅调信号配时无法突破几何瓶颈（内置反捷径验证），必须把**进口道车道渠化与专用保护左转相位协同优化**。
- **开放动作空间**：同时修改 `submission/network.net.xml`（利用 `netconvert` 重置进口道转向连接 `<connection>` 与车道功能分配，不增总车道数）与 `submission/tll.xml`（匹配相序、保护左转绿信比与全红清空时间）。
- **典型锚点**：`lingang_mec76_channel_002`（中国·上海临港）
- **15 张路网分布**：
  - `train_kb`（3 张）：Ingolstadt (1)、Luxembourg (2)
  - `test_eval`（12 张，7 座未见城市）：Bologna、Los Angeles、Madrid、Munich、Phoenix、Shanghai Lingang、Toronto

![S4 交叉口进口道渠化与保护相位协同全部 15 张真实城市路网](assets/scenarios/S4_all15.png)

---

### S5：单次连续潮汐可变导向车道（Tidal Variable Turning Lane）
- **核心交通问题**：路口流量在仿真时段内发生显著的时变反转（前半段左转/直行某一方向需求激增，后半段另一方向需求激增），任何静态配时或静态渠化都只能顾此失彼。需要在正确时刻对可变导向车道执行**单次平滑切换**，并同步切换与之匹配的信号配时方案，同时避免切换瞬间造成车道内车辆卡死或传送（teleport）。
- **开放动作空间**：组合提交 `submission/tll.xml`（多套合法配时方案）与 `submission/controller.py`（基于 `SafeTraCIProxy` 在线执行全红相位切换 `setProgram` 与可变车道权限/换道控制），支持自定义检测器 `submission/extra.add.xml`。
- **典型锚点**：`lingang_mec97_varlane_002`（中国·上海临港）
- **15 张路网分布**：
  - `train_kb`（3 张）：Ingolstadt (1)、Luxembourg (2)
  - `test_eval`（12 张，5 座未见城市）：Los Angeles、Madrid、Phoenix、Shanghai Lingang、Toronto

![S5 潮汐可变导向车道全部 15 张真实城市路网](assets/scenarios/S5_all15.png)

---

### S6：过饱和干道暂态瓶颈滞回截流（Oversaturated Arterial Hysteresis Gating）
- **核心交通问题**：下游瓶颈路段出现暂态通行能力骤降（且在不同随机种子下瓶颈持续与解除时刻存在扰动，无法靠死记硬背固定时间戳过关）；若上游放行不加节制，车流会迅速填满中间路段并回溢锁死上游主交叉口（Gridlock），同时若截流过死又会饿死主线或违背相交支路护栏阈值。
- **开放动作空间**：在 `submission/extra.add.xml` 中自主布设 E2 区域检测器感知中间路段排队占有率，结合 `submission/tll.xml` 多套放行/截流配时方案与 `submission/controller.py` 中的**在线滞回反馈截流控制器**（全红边界平滑切换），在防溢流与高吞吐之间达成动态平衡。
- **典型锚点**：`lingang_mec01_gating_002`（中国·上海临港）
- **15 张路网分布**：
  - `train_kb`（3 张）：Ingolstadt (1)、Luxembourg (2)
  - `test_eval`（12 张，8 座未见城市）：Berlin、Los Angeles、Munich、Phoenix、Rome、Seoul、Shanghai Lingang、Toronto

![S6 过饱和干道暂态瓶颈滞回截流全部 15 张真实城市路网](assets/scenarios/S6_all15.png)

---

## 五、回传结果清单与核对

评测完成（或完成任意阶段性 Track）后，运行 `./docker/run_gcp.sh export`（原生 Python 运行则直接打包 `traffic_opt/work/workspace_eval_runs/v1_frozen_<model>_s30/`，排除其中的 `workspace`、`judge_cal_runs`、`judge_heldout_*`、`checkpoints`、`best_cal_snapshot` 临时目录即可），回传以下核心文件：
1. `experiment_manifest.json`（确认协议版本、模型名、`api_base_effort` / `api_thinking_effort` 一致）
2. `tables_summary.md` & `tables_summary.json`（自动汇总的全 7 个 Track 指标表）
3. `cells/**/episode_summary.json`（逐局结构化指标与上下文/成本统计，用于跨模型显著性检验与论文作图）
4. `errors.jsonl`（如有，用于核查是否零残余报错）

非常感谢帮忙分担 GPT 系列模型测评！如在 Codex 反代接入或运行过程中遇到任何问题，把终端日志或 5 秒探针输出直接发给我即可快速定位。
