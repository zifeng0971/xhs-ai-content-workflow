# Demo Walkthrough

## Demo 目标

展示一个 API-first 的 AI 内容自动化闭环：热点进入系统，生成内容包和素材，人工发布包进入队列，metrics 回流后写入 strategy_memory，并影响下一轮选题。

## 启动步骤

### 本机 demo

终端 1：

```bash
make run
```

终端 2：

```bash
make demo
```

浏览器打开：

```text
http://localhost:8000/dashboard
```

如果没有完整 Supabase/DeepSeek 配置，可用：

```bash
source .venv/bin/activate
python scripts/seed_demo_data.py --skip-llm
```

### 真实端到端试跑演示流程

真实试跑会小批量调用 MediaCrawler 和 DeepSeek，可能产生费用。确保 `IMAGE_PROVIDER=mock`，并且 Supabase 已执行 `sql/003_add_hotspot_scoring_fields.sql`。

终端 1：

```bash
make run
```

终端 2：

```bash
make real-readiness
make real-e2e
```

如果真实试跑中途失败，优先用 resume 补跑，避免重复抓取 MediaCrawler 热点：

```bash
source .venv/bin/activate
python scripts/run_real_e2e_trial.py --yes-call-real-api --resume --skip-collection
```

如果只想补跑后半段检查、审核、mock assets 和 ready packages，不触发 DeepSeek：

```bash
source .venv/bin/activate
python scripts/run_real_e2e_trial.py --yes-call-real-api --resume --skip-collection --skip-llm
```

封面资产默认幂等：同一个 content package 已经有 `cover` asset 时会复用，不会重复生成。只有明确传入 `force=true` 才会重新生成：

```bash
curl -X POST "http://localhost:8000/assets/generate-cover?limit=3&force=true"
```

完成后打开：

```text
http://localhost:8000/dashboard
```

重点查看 `latest_hotspots`、`top_hotspots` 和 ready publish packages。这个流程不会调用 OpenAI Image、Gemini、Nano Banana，也不会自动发布小红书。

### 已验证部署 demo

Render demo URL:

```text
https://xhs-ai-content-workflow.onrender.com/dashboard
```

部署后只读检查：

```bash
APP_BASE_URL=https://xhs-ai-content-workflow.onrender.com make deploy-check-prod
```

如果已开启 Dashboard Auth：

```bash
DASHBOARD_AUTH_TOKEN=your_token APP_BASE_URL=https://xhs-ai-content-workflow.onrender.com make deploy-check-prod
```

浏览器访问可使用：

```text
https://xhs-ai-content-workflow.onrender.com/dashboard?token=your_token
```

生产 demo 当前使用 `STORAGE_PROVIDER=supabase` 和 `IMAGE_PROVIDER=mock`。它不会自动发布小红书，也不会默认调用真实图像 API、Gemini 或 Nano Banana。

## 页面/API 展示

- `/dashboard`：本地 HTML dashboard。
- `/dashboard/summary`：核心计数、最新内容、metrics、strategy memory、next topics。
- `/dashboard/strategy-memory`：策略记忆列表。
- `/dashboard/ready-packages`：人工发布队列。
- `/docs`：FastAPI OpenAPI 文档。

## 演示讲解顺序

1. 打开 `/dashboard`，说明系统不是单次生成工具，而是内容生产闭环。
2. 展示 counts 和 ready publish packages，说明人工审核队列。
3. 展示 latest metrics，说明内容表现数据进入系统。
4. 展示 strategy memory，说明数据如何转成下一轮策略。
5. 展示 next topics，说明策略反向影响选题生成。
6. 打开 `/docs`，说明所有能力都是 API-first，n8n 只做调度。

## 2 分钟 Demo Script

“这个项目是一个小红书心理测试内容自动化系统。后端用 FastAPI 管业务状态，n8n 只负责调度。它先把热点转成测试选题，再生成结构化内容包，审核合规风险后进入素材生成和人工发布队列。发布后的 metrics 会写回系统，计算 content_score，再沉淀成 strategy_memory。下一轮生成会读取这些策略记忆，所以系统会从内容表现中学习，而不是每次从零生成。”

## 当前限制

- Strategy reviewer 目前是 mock 规则版。
- 真实 DeepSeek/Supabase 配置是完整内容链路的前置条件。
- Dashboard 使用 token demo auth 保护；它不是完整用户系统，token 泄露后需要在 Render 环境变量里立即轮换。
- 不做小红书自动发布。

## 后续计划

- 接 Gemini Provider 做真实策略复盘。
- 接 Nano Banana Provider 作为图像生成备选。
- 增加远程 n8n workflow、部署监控和回滚说明。
