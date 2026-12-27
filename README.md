# Folio-Arbiter — Local-First AI Financial Trading Arbitration Agent

> **本地优先、纯决策辅助、零自动下单的美股交易前 AI 仲裁与合规体检系统**  
> *Local-first, zero-execution US Equities & ETFs pre-trade AI arbitration & compliance audit workbench — forked from `TauricResearch/TradingAgents@v0.7.1` (Apache-2.0).*

[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](pyproject.toml)
[![Zero Auto-Trading](https://img.shields.io/badge/Execution-Zero_Auto_Trading-red.svg)](#safety--non-execution-boundaries)

---

## 为什么做 Folio-Arbiter？

在多人/双人共管组合或个人纪律化投资中，交易前最大的风险往往不是“缺少看多理由”，而是**情绪化追高、隐性仓位越界、模型迎合（Sycophancy）以及反复重刷直到 AI 给出想听的答案**。

**Folio-Arbiter** 将“确定性代码硬约束”置于大模型之前，把 LLM 严格限制在**冻结证据包、有界 1 轮多空对抗、异构双厂商盲裁**的受控管道中，最终由**纯代码确定性仲裁器**给出不可篡改的一屏裁决卡。

- **双业务模式**：
  - `ARBITRATION`（双人/多人共管分歧正式仲裁）：受月度频次上限（默认 3 次/月）、`BUY/ADD` 50% 半仓折价、7 日防重刷周期锁严格约束，输出带防篡改水印的一屏裁决卡供线上同步。
  - `SELF_AUDIT`（个人/常规交易前合规体检）：独立计数、不占月度仲裁配额；但近 7 日同标的体检次数会在正式 `ARBITRATION` 裁决卡顶部强制透明披露，杜绝私下偷跑刷结果。
- **严禁自动下单（Human-in-the-Loop）**：全仓库零券商下单 SDK，Portfolio Performance MCP 客户端采用 14 工具强制只读白名单，任何写/删工具调用在发包前即抛出 `PermissionError`。

---

## 系统架构图

```mermaid
flowchart TD
    REQ["盲评输入契约 ArbitrationRequest (Pydantic extra=forbid, 零自由文本)"] --> LOCK["防重刷周期锁 & 近7日 SELF_AUDIT 披露查询 (SQLite WAL)"]
    LOCK --> COLLECT["确定性只读采集 (OpenBB 行情/财报/去重新闻 + PP MCP 14工具只读白名单)"]
    COLLECT --> BUNDLE["冻结不可变 EvidenceBundle (UTC 时间戳 + Canonical SHA-256)"]
    BUNDLE --> GATE{"前置硬规则门禁 DeterministicGate (Fail-Closed, 0 Token)"}

    GATE -- "做空 / 杠杆反向ETF / 负盈利 / 财报窗 T-5~T+1 / 高位追高 / 缺失数据 / 超月限" --> HREJ["HARD_REJECT (0 Token)"]
    GATE -- "通过 (SELL/TRIM 自动豁免买侧过滤)" --> CVETO{"一层账户硬风控 AccountConstraintChecker (整股/佣金/现金/单标的/板块/半仓折价)"}

    CVETO -- "越界或资金/持仓不足" --> CV["CODE_VETO (0 Token)"]
    CVETO -- "通过" --> DEBATE["异构多空对抗辩论 (Gemini vs DeepSeek 按单轮换角色, 限1轮交叉反驳)"]

    DEBATE --> ANON["剥离厂商身份生成匿名 DebateDossier"]
    ANON --> PANEL["异构双模型并发盲裁 (Gemini + DeepSeek, Temp <= 0.15, 严格 JSON + 对称 risk_veto)"]
    PANEL --> APIOK{"双模型均返回合法 JSON?"}

    APIOK -- "单边超时或校验失败" --> ERR["INCOMPLETE_ERROR (Fail-Closed, 自动回滚月度配额)"]
    APIOK -- "均合法" --> ARBITER{"纯代码确定性仲裁器 DeterministicArbiter (无第三模型 Chairman)"}

    ARBITER -- "任一模型 risk_veto=True" --> RVETO["RISK_VETO (对称一票否决)"]
    ARBITER -- "方向对立或任一置信度 < 0.75" --> NOACT["NO_ACTION (模型分歧默认不动)"]
    ARBITER -- "双高置信 + 含保守降仓档" --> APPC["APPROVED_CONSERVATIVE (取 min 仓位上限)"]
    ARBITER -- "双高置信 + 双 APPROVE" --> APP["APPROVED (受半仓折价与账户硬顶约束)"]

    HREJ --> AUDIT["哈希链审计存证 (SQLite SHA-256 Chain + 可选 Langfuse)"]
    CV --> AUDIT
    RVETO --> AUDIT
    NOACT --> AUDIT
    APPC --> AUDIT
    APP --> AUDIT

    AUDIT --> CARD["一屏裁决卡交付 (Markdown + 1080px 水印 PNG + 可选 Webhook + 本地 Web 控制台)"]
    CARD --> ATTR["双轨实盘归因 (#ARB vs #CONSENSUS) & OpenBB T+30/T+90 反事实回溯"]
```

---

## 十大核心机制

| # | 模块 | 核心实现 |
| :-: | :--- | :--- |
| 1 | **前置硬规则门禁（Fail-Closed）** | 调用 LLM 前纯 Python 硬拦截做空、杠杆/反向 ETF（内置短久期国债 ETF 防误杀豁免）、个股负盈利（常规 ETF 豁免）、财报窗（`T-5 ~ T+1` 交易日）、高位追高、缺失核心数据与月度频次上限；`SELL/TRIM` 自动豁免买侧入场过滤；`ARBITRATION` 买单强制 50% 半仓折价。 |
| 2 | **盲评输入脱敏** | `ArbitrationRequest` 采用 Pydantic v2 `extra="forbid"`，仅接收客观标的、账户、动作、周期与可选规模；人类主观理由仅可在裁决锁定后写入物理隔离的 `post_verdict_notes` 表。 |
| 3 | **冻结证据包与私有账本** | OpenBB 统一采集美股行情、Wilder RSI、财报、去重新闻与缓存 GICS 板块；抽象只读 `PortfolioLedgerProvider` 支持本地 Portfolio Performance MCP（强制 14 工具只读白名单）与离线 XML 解析，支持多券商分账户约束配置。 |
| 4 | **有界异构多空辩论** | Gemini 与 DeepSeek 按单确定性轮换扮演 Bull / Bear，基于同一冻结证据包并发输出初始论据并严格限制 **1 轮交叉反驳**，输出剥离模型身份的匿名 `DebateDossier`。 |
| 5 | **两层对称风控一票否决** | Layer-1 纯代码精确验算现金、阶梯佣金、整股向下取整、单标的与板块集中度（`CODE_VETO`）；Layer-2 双模型终审对称携带 `risk_veto` 布尔开关，任一触发即短路 `RISK_VETO`。 |
| 6 | **异构双模型并发盲裁** | 基于 `LiteLLM + Instructor` 直连两家原生异构厂商（默认 `gemini/gemini-2.5-pro` + `deepseek/deepseek-chat`），启动强断言 `provider(A) != provider(B)`，低温（`<= 0.15`）+ 严格 JSON Schema，无第三模型“和稀泥”。 |
| 7 | **禁止自动下单** | 全链路零券商交易 SDK、零实盘执行逻辑；保留完整人类最终拍板权。 |
| 8 | **防重刷周期锁与哈希链** | SQLite WAL 事务级 7 日周期锁（`(account_id, ticker, BUY_SIDE|SELL_SIDE)`），首次正式裁决标 `OFFICIAL` 并授 `#ARB-...` 短码，周期内重跑强制标 `INVALID_REROLL`；每条记录串联 `prev_run_sha256 -> run_sha256` 支持防篡改校验。 |
| 9 | **极简一屏裁决卡** | 自动渲染 7 区块精炼 Markdown 与 `1080px` Pillow 防篡改水印 PNG 裁决卡（含裁决徽章、半仓/整股硬边界、双模型摘要、3 条致命风险、客观失效退出条件与哈希页脚），支持一键复制/下载与可选 Webhook 推送。 |
| 10 | **实盘绩效归因与反事实回溯** | 支持 `#ARB-...` / `#CONSENSUS` 双轨打标（PP XML 备注扫描 + Web 端一键绑定），定期对比“AI 仲裁单 vs 人工共识单”胜率/收益，并通过 OpenBB 回溯被否决/拦截单的 T+30/T+90 反事实表现。 |

---

## 纯代码确定性仲裁矩阵

| 判定优先级 | 条件 | 最终裁决 | 生效仓位上限 |
| :---: | :--- | :--- | :--- |
| 1 | 任一模型超时或 JSON 校验耗尽重试 | `INCOMPLETE_ERROR` | `0%`（不锁定、回滚月度配额） |
| 2 | `Model A` 或 `Model B` 触发 `risk_veto=True` | `RISK_VETO` | `0%` |
| 3 | 双模型均返回 `REJECT` | `REJECTED` | `0%` |
| 4 | 方向对立（`APPROVE*` vs `REJECT`）或任一置信度 `< 0.75` | `NO_ACTION` | `0%`（分歧默认不动） |
| 5 | 双高置信同向，且至少一方为 `APPROVE_REDUCED` | `APPROVED_CONSERVATIVE` | `min(cap_A, cap_B, hard_cap)` |
| 6 | 双高置信且双 `APPROVE` | `APPROVED` | `min(cap_A, cap_B, hard_cap)` |

---

## 快速开始（Quick Start）

### 1. 环境安装（Python 3.11+ & Node 22+）

```powershell
# 创建并激活独立 Python 虚拟环境
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\pip.exe install -e ".[dev]"

# 可选：安装轻量本地 Web 控制台依赖
cd web
npm ci
cd ..
```

### 2. 配置环境变量与账户约束

将 `.env.example` 复制为 `.env`（或直接配置在操作系统环境变量中，`AppSettings` 会自动读取，并兼容 `PP_MCP_FolioLab` 作为 `PP_MCP_TOKEN` 的回退别名）：

```dotenv
MODEL_A=gemini/gemini-2.5-pro
MODEL_B=deepseek/deepseek-chat
GEMINI_API_KEY=your_gemini_key
DEEPSEEK_API_KEY=your_deepseek_key

# Portfolio Performance 本地只读 MCP（桌面端需开启 Preferences -> MCP Server & REST API）
PP_MCP_URL=http://127.0.0.1:5712/mcp
PP_MCP_TOKEN=your_pp_mcp_token   # 亦可直接复用系统变量 PP_MCP_FolioLab
PP_FILE_ALIAS=your_file_alias
# 可选：离线只读 PP XML 文件路径（用于未启动桌面端兜底或扫描 #ARB/#CONSENSUS 备注）
PP_XML_PATH=
```

按你的实际券商与 Portfolio Performance 账户名调整 [`config/accounts_constraints.yaml`](config/accounts_constraints.yaml)（规则阈值位于 [`config/rules.yaml`](config/rules.yaml)）。

### 3. CLI 使用示例（`arb`）

```powershell
# 1) 0-Token 前置硬门禁测试（杠杆 ETF 直接 HARD_REJECT）
.\.venv\Scripts\arb.exe run --mode ARBITRATION --account IBKR-Joint-USD --ticker TQQQ --action BUY --horizon SWING

# 2) 发起个人合规体检（SELF_AUDIT，不占用月度仲裁配额）
.\.venv\Scripts\arb.exe run --mode SELF_AUDIT --account IBKR-Joint-USD --ticker MSFT --action BUY --horizon CORE

# 3) 发起双人分歧正式仲裁（ARBITRATION，受月限/半仓折价/7日锁约束并生成水印 PNG 裁决卡）
.\.venv\Scripts\arb.exe run --mode ARBITRATION --account IBKR-Joint-USD --ticker MSFT --action BUY --horizon CORE

# 4) 查看历史、校验哈希链防篡改、事后追加隔离人类备注
.\.venv\Scripts\arb.exe history --limit 20
.\.venv\Scripts\arb.exe verify-chain
.\.venv\Scripts\arb.exe note <run_id> --author Alice --text "事后复盘记录（绝不进入 LLM）"

# 5) 实盘归因同步与 T+30/T+90 反事实报表
.\.venv\Scripts\arb.exe attribution sync
.\.venv\Scripts\arb.exe attribution report
```

### 4. 启动轻量本地 Web 控制台

```powershell
# 终端 1：启动 FastAPI 本地服务（仅监听 127.0.0.1:8010）
.\.venv\Scripts\arb.exe web --port 8010

# 终端 2：启动 React 本地控制台
cd web
npm run dev
```

### 5. 运行测试与静态检查

```powershell
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\pytest.exe -v --cov=arbitration --cov-report=term-missing

cd web
npm run typecheck
npm run build
```

---

## Safety & Non-Execution Boundaries

- 本项目**仅用于投资研究与交易前纪律辅助决策**，不构成任何投资建议。
- 严禁接入任何券商自动下单 API；任何写操作均被架构与单测双重阻断。
- 请勿将真实 `.env`、`data/arbiter.db` 或含个人持仓金额的本地导出文件提交至公开仓库。

---

## Upstream Attribution & License

本项目基于 [`TauricResearch/TradingAgents`](https://github.com/TauricResearch/TradingAgents) **`v0.7.1`**（commit `c4544913a14ed3df5f1ed7b9e8483270ce20682a`）衍生开发，完整保留并遵循 **Apache License 2.0** 协议。详细的上游裁剪与改造清单请参阅 [`UPSTREAM_BASE.md`](UPSTREAM_BASE.md)。
