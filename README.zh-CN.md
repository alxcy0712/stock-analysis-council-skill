# Stock Analysis Council

[English README](README.md)

Stock Analysis Council 是一个事实优先的股票研究 skill，面向 OpenClaw、飞书和本地命令行运行。项目会先构建冻结事实包，再按资产类别和行业模板路由，把同一份事实包交给固定 12 席投资委员会，完成席位校验后输出 `formal`、`draft` 或 `blocked` 报告。

## 核心能力

- 通过内置 AkShare 兼容 HTTP collector 采集公开行情、公告和财务数据。
- 支持 `贵州茅台`、`腾讯控股`、`600519.SH`、`0700.HK` 这类名称或代码输入。
- 在席位执行前冻结已验证事实。
- 12 个固定席位共用同一份冻结事实包。
- 通过证据、schema、席位覆盖和验证门禁控制发布状态。
- 输出飞书兼容 Markdown、本地 Markdown 或结构化 JSON 摘要。

## 安全与发布门禁

正式发布需要同时满足：

- 12/12 席位执行完成。
- 每个席位输出符合 schema。
- 每个引用的 `claim_id` 存在于冻结事实包。
- 关键事实达到配置要求的验证等级。
- 占位 URL、空 URL、缺失抓取时间戳会触发阻断。

`draft` 模式保留已验证事实、研究评分、信心值、数据缺口和待解决项。正式评级、目标价、交易建议和仓位建议只在 `formal` 报告中出现。

## 主流程

1. `discover -> fetch -> normalize -> reconcile -> freeze_fact_packet`
2. `classify asset -> select template family -> compile active template`
3. `fanout_12_agents -> validate_outputs -> synthesize -> publish`

每个席位只基于冻结事实包中的已验证 `claim_id` 形成观点。

## 架构

![Stock Analysis Council 架构图](docs/stock-analysis-council-architecture.svg)

架构说明见 [docs/stock-analysis-council-architecture.md](docs/stock-analysis-council-architecture.md)。

## 12 席委员会

固定席位：

- `buffett`
- `munger`
- `klarman`
- `duan`
- `fisher`
- `lynch`
- `marks`
- `bogle`
- `retail`
- `institutional`
- `technical`
- `policy`

席位 prompt 位于 `assets/prompts/`，席位注册表位于 `config/masters.json`。

## 输出模式

| 模式 | 含义 | 评分策略 |
|---|---|---|
| `formal` | 模板最低数据、证据验证和 12 席全部通过 | 输出正式评分、评级和最终结论 |
| `draft` | 已有可用验证事实，同时正式门禁仍有缺口 | 输出研究评分、信心值和诊断信息 |
| `blocked` | 证据、基础设施、schema 或席位执行触发阻断 | 输出阻断原因和修复方向 |

## 支持范围

内置结构化采集当前重点覆盖：

- A 股个股：行情、公司资料、年报公告链接、财务摘要、年度利润表。
- 港股个股：行情、核心指标、年度财务分析、年度利润表。
- 基于公开股票列表的公司名到证券代码解析。

ETF、指数、期货和商品模板位于 `config/templates.json`。这些资产的结构化采集覆盖取决于宿主数据源。

## 安装

使用 Python 3.10 或更新版本。

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install requests beautifulsoup4 lxml
```

默认回归测试使用本地 fake 数据。实时 AkShare 诊断需要网络访问和可用上游接口。

## 快速运行

本地分析：

```bash
python scripts/run_council.py "贵州茅台" --summary-only --pretty
python scripts/run_council.py "腾讯控股" --summary-only --pretty
python scripts/run_council.py "600519.SH" --stream-progress --summary-only
```

输出紧凑文本摘要：

```bash
python scripts/run_council.py "600519.SH" --output summary --summary-only
```

输出本地 Markdown：

```bash
python scripts/run_council.py "600519.SH" --platform local --report-format markdown_doc
```

## Python API

```python
from scripts.akshare_collector import AkshareCollector
from scripts.orchestrator import CouncilOrchestrator

council = CouncilOrchestrator(
    output_format="markdown_doc",
    data_collector=AkshareCollector(),
)

report = await council.analyze("600519.SH", "贵州茅台")
print(report.pipeline_status)
print(report.report_mode)
print(report.report_url)
```

## 飞书和 OpenClaw 集成

使用 `ChatProgressBridge` 发送聊天进度，用 `feishu_publisher` 处理最终报告文档。

```python
from stock_analysis_council import (
    AkshareCollector,
    ChatProgressBridge,
    CouncilOrchestrator,
)

collector = AkshareCollector()

async def send_chat_progress(markdown: str, event: dict, **_: object):
    ...

council = CouncilOrchestrator(
    output_format="feishu_doc",
    data_collector=collector,
    heartbeat_interval_seconds=10.0,
    progress_callback=ChatProgressBridge(
        sender=send_chat_progress,
        interval_seconds=10.0,
    ),
)

report = await council.analyze("600519.SH", "贵州茅台")
```

完整宿主协议见 `FEISHU_INTEGRATION.md` 和 `references/harness-contract.md`。

## 补充证据

宿主可以在结构化 collector 后合并补充证据：

```bash
python scripts/run_council.py 腾讯控股 \
  --platform local \
  --evidence-override evidence_override.json \
  --output summary
```

补充证据会进入统一来源分级、双源验证、模板门禁和 12 席门禁。格式见 `references/evidence-override-format.md`。

## 关键文件

| 路径 | 作用 |
|---|---|
| `scripts/orchestrator.py` | 数据模型、事实包构建、模板路由、12 席执行、校验、发布门禁、评分 |
| `scripts/akshare_collector.py` | A 股和港股 stage-1 事实采集的 AkShare 兼容 HTTP collector |
| `scripts/feishu_generator.py` | `formal`、`draft`、`blocked` 报告 Markdown 渲染 |
| `scripts/progress_bridge.py` | OpenClaw 和飞书聊天进度 Markdown |
| `scripts/run_council.py` | 本地 CLI 入口 |
| `scripts/batch_processor.py` | 批量分析和正式报告排名 |
| `config/templates.json` | 资产类别和行业模板矩阵 |
| `config/masters.json` | 固定 12 席委员会注册表 |
| `config/weights.json` | 评分权重和风险调整 |
| `assets/prompts/` | 席位 persona prompt 和共享席位契约 |
| `references/harness-contract.md` | 外部 runner 和 synthesis harness 契约 |
| `FEISHU_INTEGRATION.md` | 飞书和 OpenClaw 接入说明 |
| `docs/stock-analysis-council-architecture.md` | 架构说明 |
| `docs/stock-analysis-council-architecture.svg` | 架构图 |
| `docs/scoring-confidence.md` | 研究评分和信心值策略 |
| `test.py` | 回归和契约测试 |

## 开发检查

完整本地回归：

```bash
python test.py
```

重点评分和进度检查：

```bash
python - <<'PY'
import asyncio
from test import (
    test_draft_fallback_keeps_12_seats_active,
    test_draft_report_includes_research_score_confidence_and_data_gaps,
    test_render_progress_markdown_includes_draft_diagnostics,
)

async def main():
    await test_draft_fallback_keeps_12_seats_active()
    await test_draft_report_includes_research_score_confidence_and_data_gaps()
    await test_render_progress_markdown_includes_draft_diagnostics()

asyncio.run(main())
PY
```

实时上游诊断：

```bash
python test.py --live-akshare-diagnostics
```

## 仓库清理

正常运行会生成本地文件：

- `logs/`
- `reports/`
- `__pycache__/`
- `.DS_Store`
- `.venv/`
- 本地 `evidence_override*.json`
- 本地 `.env` 文件

`.gitignore` 已配置这些本地文件。推荐提交源码、配置、prompt、references 和 docs。

## GitHub 上传步骤

推荐把本目录作为独立 GitHub 仓库上传。

1. 进入项目目录：

```bash
cd /path/to/stock-analysis-council
```

2. 初始化独立仓库：

```bash
git init
git branch -M main
```

3. 确认上传清单：

```bash
git status --short
git ls-files --others --exclude-standard
```

4. 运行发布前检查：

```bash
python test.py
```

同时运行本地敏感信息扫描，确认源码和文档适合公开发布。

5. 添加并提交：

```bash
git add .gitignore README.md README.zh-CN.md AGENTS.md FEISHU_INTEGRATION.md SKILL.md __init__.py assets config docs examples.py references scripts test.py
git commit -m "docs: prepare public github release"
```

6. 在 GitHub 创建空仓库，例如 `stock-analysis-council`，复制仓库地址。

7. 绑定远端并推送：

```bash
git remote add origin git@github.com:<your-user>/stock-analysis-council.git
git push -u origin main
```

使用 HTTPS 远端时：

```bash
git remote add origin https://github.com/<your-user>/stock-analysis-council.git
git push -u origin main
```

## 变更守则

- 保留结构化 collector 优先路由。
- 保留固定 12 席委员会。
- 保留正式发布门禁。
- 保留每个引用 claim 到冻结事实包的可追溯性。
- 将草稿研究评分作为带信心值的研究输出。
- 优先增强验证，再增加叙事。
