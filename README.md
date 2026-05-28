# xhs-ai-content-workflow

API-first AI 内容自动化工作流，用于“小红书类心理测试内容”的生产闭环：从热点、选题、内容、视觉资产、人工发布包，到 metrics 和 strategy_memory 反向驱动下一轮生成。

当前不会做小红书自动发布。原因是自动发布涉及平台规则、账号风控、人工审核和合规责任，当前版本只输出人工发布包，由人确认后再发布。

## 架构图

```mermaid
flowchart TD
  A["n8n Schedule Trigger"] --> B["FastAPI /workflow/run-daily"]
  B --> C["hotspots -> topics"]
  C --> D["topics -> content_packages"]
  D --> E["content review"]
  E --> F["mock/openai/nano image provider"]
  F --> G["assets"]
  G --> H["GET /publish-packages/ready"]
  H --> I["Human review and manual publish"]
  J["metrics"] --> K["strategy_memory"]
  K --> C
```

## 本机环境要求

- 推荐 Python 3.11
- 项目提供 `.python-version`：`3.11.9`
- 不要使用 `/tmp` 临时虚拟环境
- 如果本机没有 `python3.11` 或 `python3 --version` 不是 3.11/3.12，请先安装 Python 3.11 或 3.12

## 安装步骤

```bash
cd xhs-ai-content-workflow
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

也可以显式使用：

```bash
python3.11 -m venv .venv
```

## Make 命令

```bash
make install
make run
make test
make check
make smoke
make workflow
make seed-metrics
make feedback
make demo
make dashboard
make image-mock
make image-openai-dry
make storage-local
make storage-supabase-dry
make hotspots-mock
make hotspots-mediacrawler-dry
make hotspots-aggregate-mock
make hotspots-aggregate-dry
make real-readiness
make real-e2e
```

- `make install`：使用 `python3.11` 创建项目内 `.venv` 并安装依赖。
- `make run`：启动 FastAPI，本地默认端口 `8000`。
- `make test`：运行 `pytest -q`。
- `make check`：运行 `py_compile` 和 pytest。
- `make smoke`：运行本机 API smoke test。
- `make workflow`：模拟 n8n daily pipeline，只调用 `/health`、`/workflow/run-daily`、`/publish-packages/ready`。
- `make seed-metrics`：通过 API 插入本机 mock metrics。
- `make feedback`：运行 daily workflow，并追加 feedback loop。
- `make demo`：通过 API 生成一组 dashboard 展示数据。
- `make dashboard`：打印本地 dashboard 打开方式。
- `make image-mock`：使用 mock provider 生成本地测试图。
- `make image-openai-dry`：初始化 OpenAI image provider，但不调用真实外部 API。
- `make storage-local`：测试本地 storage provider。
- `make storage-supabase-dry`：初始化 Supabase storage provider，但不真实上传。
- `make hotspots-mock`：测试 mock hotspot provider，不调用外部 API。
- `make hotspots-mediacrawler-dry`：初始化 MediaCrawler hotspot provider 并检查配置状态，不调用真实 MediaCrawler。
- `make hotspots-aggregate-mock`：dry-run mock 热点聚合和评分，不写库、不调用外部 API。
- `make hotspots-aggregate-dry`：dry-run mock+mediacrawler_xhs 聚合，跳过真实 MediaCrawler 调用。
- `make real-readiness`：检查真实 E2E 需要的配置是否存在，不打印 secret、不调用外部 API。
- `make real-e2e`：小批量真实调用 MediaCrawler 和 DeepSeek 跑端到端试验，可能产生费用。

如果 `python3.11` 不存在，请先安装 Python 3.11；不要使用 `/tmp` 临时虚拟环境。

## .env 配置

```bash
cp .env.example .env
```

本地第一阶段建议：

```env
APP_ENV=local
APP_BASE_URL=http://127.0.0.1:8000
IMAGE_PROVIDER=mock
LOCAL_STORAGE_DIR=storage
```

文本生成和数据库工作流需要配置 Supabase 与 DeepSeek 环境变量。真实图像 API 不是本地启动必需项，`IMAGE_PROVIDER=mock` 时不需要图像 API key。

## Supabase schema

SQL 已独立放在：

- `sql/001_init_schema.sql`
- `sql/002_seed_dev_data.sql`

在 Supabase SQL Editor 中先执行 `001_init_schema.sql`，需要开发样例数据时再执行 `002_seed_dev_data.sql`。

## 本地启动

```bash
source .venv/bin/activate
uvicorn app.main:app --reload --port 8000
```

验证：

```bash
curl http://localhost:8000/health
```

统一响应格式：

```json
{"ok": true, "data": {"status": "ok"}, "error": null}
```

## Smoke test

服务启动后运行：

```bash
make smoke
```

也可以手动运行：

```bash
source .venv/bin/activate
python scripts/run_local_smoke_test.py
```

它会按顺序调用：

1. `/health`
2. `/hotspots/seed`
3. `/topics/generate-from-hotspots`
4. `/content/generate`
5. `/content/review`
6. `/assets/generate-cover`
7. `/publish-packages/ready`

注意：完整 smoke test 需要 Supabase 和 DeepSeek 配置。若只想验证本机 API，请运行 `/health` 和 `make test`。

图像生成默认使用 `IMAGE_PROVIDER=mock`，这是为了保证本机 smoke test 不会被真实图像 API、余额、网络或供应商状态卡住。接真实图像 provider 前，mock provider 应该始终保持可用。

## v0.3 本机验证流程

```bash
pwd
python3 --version
which python3
ls -la .venv
source .venv/bin/activate && python --version
make check
```

需要完整 API 链路时：

```bash
# 终端 1
make run

# 终端 2
make smoke
```

## n8n 接入

n8n 只做调度和通知，不写复杂业务逻辑。

推荐 workflow 文件：

- `n8n/workflow_daily_content_pipeline.json`
- `n8n/workflow_daily_content_pipeline.md`

导入 n8n 后，根据你的部署方式设置 `APP_BASE_URL`：

- n8n 本机安装：`http://localhost:8000`
- n8n Docker：`http://host.docker.internal:8000`
- 远程服务器：你的公网或内网 API 地址

最小节点：

```text
Schedule Trigger
↓
HTTP Request GET /health
↓
HTTP Request POST /workflow/run-daily
↓
HTTP Request GET /publish-packages/ready
↓
通知人工审核
```

详见 `n8n/README.md`。

不用 n8n 时，可在本机模拟调度契约：

```bash
# 终端 1
make run

# 终端 2
make workflow
```

v0.4 仍然使用 mock 图像 provider，目的是固定调度契约时不被真实图像 API 的成本、网络、余额或供应商状态影响。v0.5 可以接真实 image provider，但应保留 mock provider，并不改 n8n 调度契约。

v0.4 仍不接小红书自动发布。人工审核和手动发布是当前合规边界，后端只提供 ready publish package。

## Local Dashboard

本地开发统一启动最新版 Dashboard：

```bash
python scripts/dev_server.py --kill-existing
```

打开：

```text
http://127.0.0.1:8001/dashboard
```

API Docs：

```text
http://127.0.0.1:8001/docs
```

如果看到老版页面，先重启 `dev_server` 并强刷浏览器。Dashboard 页头会显示 `app_version`、`process_id`、`started_at`、`current_port`，用于确认当前打开的是最新本地服务。

Dashboard 展示：

- 表计数：hotspots、topics、content_packages、assets、posts、metrics、strategy_memory
- ready publish packages
- latest metrics
- strategy memory
- next topics
- API links 和 demo command hints

这是 local demo dashboard。生产部署应开启 Dashboard Auth，不建议公网裸露未保护的 dashboard。

Demo 运行：

```bash
# 终端 1
python scripts/dev_server.py --kill-existing

# 终端 2
make demo

# 浏览器
open http://127.0.0.1:8001/dashboard
```

如果没有 DeepSeek/Supabase 完整配置，可以先运行：

```bash
source .venv/bin/activate
python scripts/seed_demo_data.py --skip-llm
```

Quiz Product 的 Dashboard 手动生成默认使用 preview 模式：`QUIZ_GENERATION_DEFAULT_MODE=preview`、`QUIZ_PREVIEW_MODEL=deepseek-v4-flash`。Final/enhance 模式使用 `QUIZ_FINAL_MODEL=deepseek-v4-pro`。模型只用于生成测试商品内容；用户答题、提交、结果匹配和结果页渲染不会调用模型，结果页只读取预生成 profile，并用本地维度分数和相似度匹配生成展示。

稳定演示 Quiz Product 可运行：

```bash
source .venv/bin/activate
python scripts/seed_demo_quiz.py --base-url http://127.0.0.1:8001
```

如果 DeepSeek 长输出出现 `Response ended prematurely`，可以先关闭 API-level JSON response format、取消主动 `max_tokens`，并单套生成排查：

```env
DEEPSEEK_USE_RESPONSE_FORMAT=false
DEEPSEEK_REQUEST_TIMEOUT_SECONDS=180
DEEPSEEK_THINKING_ENABLED=true
DEEPSEEK_REASONING_EFFORT=max
QUIZ_GENERATION_MAX_TOKENS=
```

```bash
python scripts/seed_three_demo_quizzes.py \
  --base-url http://127.0.0.1:8001 \
  --use-llm \
  --force-regenerate \
  --local-hotspot \
  --only pet
```

## v0.5 OpenAI Image Provider

OpenAI Image Provider 已接入真实实现，但本机测试仍默认推荐：

```env
IMAGE_PROVIDER=mock
```

`.env` 中 OpenAI 图像相关配置为：

```env
OPENAI_API_KEY=
OPENAI_IMAGE_MODEL=gpt-image-2
```

dry run，不调用真实外部 API：

```bash
make image-openai-dry
```

mock 本地测试：

```bash
make image-mock
```

手动真实调用示例。注意，这会产生真实图像 API 费用：

```bash
source .venv/bin/activate
IMAGE_PROVIDER=openai python scripts/test_image_provider.py --provider openai --yes-call-real-api --prompt "clean vertical background for a Xiaohongshu personality test cover, no text"
```

不要把 `OPENAI_API_KEY` 写入代码、README、SQL、测试、日志或 Git 提交。

## v0.6 Metrics + Strategy Memory

v0.6 增加数据闭环：

```text
metrics
↓
content_score
↓
strategy_memory
↓
next_topics
↓
topic/content generation strategy context
```

插入 mock metrics：

```bash
# 终端 1
make run

# 终端 2
make seed-metrics
```

运行 feedback loop：

```bash
# 终端 1
make run

# 终端 2
make feedback
```

`POST /metrics/insert` 会计算 `like_rate`、`save_rate`、`comment_rate`、`order_rate`、`follow_rate` 和 `content_score`。`POST /strategy/review` 会把高分标题模式、避用词、prompt 更新、winning/losing topics 写入 `strategy_memory`，并把 `next_topics` 写入 `topics`。

下一轮 topic/content generation 会读取最近的 `strategy_memory`，把高分 title pattern、avoid words、prompt updates 和 winning topics 作为短上下文加入生成请求。没有 strategy memory 时会正常运行。

这是项目核心壁垒：内容不是一次性生成，而是让真实表现数据反向影响选题、标题和结果风格。

当前 strategy reviewer 是 mock 规则版本，只基于可用 metrics 和内容字段做结构化复盘。未来接 Gemini 时，应通过 Provider 层接入，不要把 Gemini SDK 直接写进 service。

## Roadmap

- v1.0：部署到 Render/Railway/Fly.io 并做真实环境 smoke test。
- v1.1：Dashboard auth、访问控制和生产运维加固。
- v1.2：Gemini Provider 真实策略复盘，替换 mock strategy reviewer。

## v0.8 Storage + Deployment

Storage Provider:

- `STORAGE_PROVIDER=local`：默认，本地资产保存到 `LOCAL_STORAGE_DIR`，并通过 `/storage/...` 在 dashboard 和发布包中展示。
- `STORAGE_PROVIDER=supabase`：上传到 Supabase Storage，返回远程 public URL。需要配置 `SUPABASE_STORAGE_BUCKET`。

本地测试：

```bash
make storage-local
make storage-supabase-dry
```

真实 Supabase 上传需要手动显式执行：

```bash
source .venv/bin/activate
STORAGE_PROVIDER=supabase python scripts/test_storage_provider.py --provider supabase --yes-upload
```

Docker:

```bash
docker build -t xhs-ai-content-workflow .
docker run --rm -p 8000:8000 -e IMAGE_PROVIDER=mock -e STORAGE_PROVIDER=local xhs-ai-content-workflow
```

部署说明见 `docs/deployment.md`。

资产路径流转：

```text
image provider -> PIL template -> storage provider -> assets.image_url -> dashboard / publish package
```

## v0.9 Deployment Readiness

新增部署前/部署后检查能力：

- `GET /config/check?mode=local`
- `GET /config/check?mode=production`
- `GET /config/check?mode=storage-supabase`
- `GET /config/check?mode=image-openai`

这些接口只返回变量是否缺失、当前 provider 名称和风险 warning，不返回任何 secret 值。

部署 smoke test：

```bash
# 本机或本地容器
make deploy-check

# 远程部署后
APP_BASE_URL=https://your-app.example.com make deploy-check-prod
```

Docker:

```bash
docker build -t xhs-ai-content-workflow .
docker run --rm -p 8000:8000 --env-file .env.production.example xhs-ai-content-workflow
```

`.env.production.example` 只包含 placeholder。真实部署时请在 Railway/Render/Fly.io 等平台的 secret/env 面板中配置真实值，不要提交 `.env`。

v0.9 不会调用 DeepSeek、Gemini、OpenAI Image，也不会上传 Supabase Storage；`scripts/deployment_smoke_test.py` 只做只读健康检查。

## v1.0 Verified Deployment

v1.0 已完成真实部署链路实测：

- GitHub private repository: `dfang890/xhs-ai-content-workflow`
- Render Web Service: `https://xhs-ai-content-workflow.onrender.com`
- Runtime: Dockerfile on Render Free instance
- Supabase schema: 已执行 `sql/001_init_schema.sql`
- Supabase Storage bucket: `content-assets`
- Production storage: `STORAGE_PROVIDER=supabase`
- Production image provider: `IMAGE_PROVIDER=mock`

部署后只读验证命令：

```bash
APP_BASE_URL=https://xhs-ai-content-workflow.onrender.com make deploy-check-prod
```

也可以直接检查：

```bash
curl https://xhs-ai-content-workflow.onrender.com/health
curl "https://xhs-ai-content-workflow.onrender.com/config/check?mode=production"
curl https://xhs-ai-content-workflow.onrender.com/dashboard/summary
curl "https://xhs-ai-content-workflow.onrender.com/publish-packages/ready?limit=1"
```

当前生产 demo 仍使用 mock image provider，避免默认调用真实图像 API 产生费用。Dashboard 暂时可用于 demo 展示，但没有鉴权，不建议长期公网裸露。后续应优先补 dashboard auth，再接 Gemini Provider 或 Nano Banana Provider。

## v1.1 Dashboard Auth

Dashboard Auth 用于保护公网 demo 页面和 dashboard API。默认本地关闭：

```env
DASHBOARD_AUTH_ENABLED=false
DASHBOARD_AUTH_TOKEN=
```

生产环境建议在 Render 环境变量中设置：

```env
DASHBOARD_AUTH_ENABLED=true
DASHBOARD_AUTH_TOKEN=<set in Render secret env>
```

受保护路径：

- `GET /dashboard`
- `GET /dashboard/summary`
- `GET /dashboard/strategy-memory`
- `GET /dashboard/ready-packages`

认证方式：

```bash
curl -H "Authorization: Bearer your_token" https://your-app.example.com/dashboard/summary
curl "https://your-app.example.com/dashboard?token=your_token"
```

部署后检查受保护 dashboard：

```bash
DASHBOARD_AUTH_TOKEN=your_token APP_BASE_URL=https://your-app.example.com make deploy-check-prod
```

不要把 `DASHBOARD_AUTH_TOKEN` 写入 Git、README、issue、PR、截图或日志。token 泄露后，应立刻在 Render 环境变量里轮换并重新部署。这是 demo auth，不是完整用户系统。

## v1.2 MediaCrawler Hotspot Collector

v1.2 把人工 seed 热点升级为 provider-based hotspot collection：

```text
MediaCrawler -> hotspots -> topics -> content
```

本机开发和测试仍优先使用 `mock` provider；`manual` 表示保留人工 `/hotspots/seed` 流程，不自动采集。

MediaCrawler 已替代旧的第三方采集 provider。配置项：

```env
HOTSPOT_PROVIDER=manual
MEDIACRAWLER_ENABLED=true
MEDIACRAWLER_PROJECT_DIR=external/MediaCrawler
MEDIACRAWLER_OUTPUT_DIR=data/mediacrawler/xhs
MEDIACRAWLER_PLATFORM=xhs
MEDIACRAWLER_CRAWL_TYPE=search
MEDIACRAWLER_LOGIN_TYPE=qrcode
MEDIACRAWLER_SAVE_OPTION=json
MEDIACRAWLER_MAX_ITEMS=30
MEDIACRAWLER_INGEST_API_TOKEN=
HOTSPOT_SOURCE_WEIGHTS_JSON={"mock":1.0,"mediacrawler_xhs":1.0,"manual":0.8}
HOTSPOT_MIN_SCORE=0
HOTSPOT_DEDUPE_SIMILARITY_THRESHOLD=0.85
```

Render 环境变量示例：

```env
HOTSPOT_PROVIDER=mediacrawler_xhs
MEDIACRAWLER_INGEST_API_TOKEN=<secret>
MEDIACRAWLER_PROJECT_DIR=external/MediaCrawler
MEDIACRAWLER_OUTPUT_DIR=data/mediacrawler/xhs
```

新增 API：

```bash
curl -X POST "http://localhost:8000/hotspots/collect?provider=mock&limit=10"
curl -X POST "http://localhost:8000/hotspots/collect?provider=mediacrawler_xhs&limit=20"
curl -X POST "http://localhost:8000/workflow/run-daily?collect_hotspots=true&hotspot_provider=mock"
```

本地 provider 检查：

```bash
make hotspots-mock
make hotspots-mediacrawler-dry
```

采集和导入：

```bash
source .venv/bin/activate
python scripts/run_mediacrawler_xhs_collect.py --keywords "恋爱测试,MBTI,原生家庭,职场人格,宠物人格,两性关系"
python scripts/import_mediacrawler_xhs_output.py --file data/mediacrawler/xhs/<output>.json --dry-run --limit 20
python scripts/import_mediacrawler_xhs_output.py --file data/mediacrawler/xhs/<output>.json --push --api-base-url http://localhost:8000 --token "$MEDIACRAWLER_INGEST_API_TOKEN"
```

n8n 可选 workflow:

```text
n8n/workflow_daily_with_hotspot_aggregation.json
```

详细说明见 `docs/hotspot_collection.md`。不要把 `MEDIACRAWLER_INGEST_API_TOKEN` 写入 Git、README、SQL、测试或日志。

建议先用公开热榜或公开内容源验证 actor 输出结构，不建议一开始抓需要复杂登录态、强风控或敏感账号权限的平台。

## v1.3 Hotspot Aggregation and Scoring

v1.3 在单源 collection 之后增加多源聚合与 rule-based 评分：

```text
MediaCrawler/mock sources -> aggregation -> hotspots -> topics -> content
```

`collect` 和 `aggregate` 的区别：

- `POST /hotspots/collect`：单个 provider 采集、清洗、去重后写入。
- `POST /hotspots/aggregate`：多个 sources 采集、按 keyword 合并、评分、按最低分过滤后写入。

新增 API：

```bash
curl -X POST "http://localhost:8000/hotspots/aggregate?sources=mock&limit=10"
curl -X POST "http://localhost:8000/hotspots/aggregate?sources=mock,mediacrawler_xhs&limit=20&min_score=60"
curl -X POST "http://localhost:8000/workflow/run-daily?aggregate_hotspots=true&hotspot_sources=mock&hotspot_min_score=50"
```

评分由四部分组成，不接 LLM：

```text
final_hotspot_score =
0.25 * heat_score
+ 0.25 * controversy_score
+ 0.25 * testability_score
+ 0.15 * commercial_fit_score
- 0.20 * risk_score
```

再乘以 `HOTSPOT_SOURCE_WEIGHTS_JSON` 中的 source weight，并限制到 0-100。

## v1.4 Hotspot Scoring Schema

v1.4 将热点评分从临时字段升级为正式 schema：

- `heat_score`：provider 返回的原始热度或趋势热度。
- `final_hotspot_score`：综合可用性得分，用于排序进入 topics/content 链路。
- `score_breakdown`：`heat_score`、`controversy_score`、`testability_score`、`commercial_fit_score`、`risk_score`、`source_weight`。
- `score_reasons`：规则命中的可解释打分理由。
- `source_count`：聚合后来源数量。
- `source_detail`：来源列表、来源权重和重复合并信息。

已有 Supabase 数据库需要执行 migration：

```text
sql/003_add_hotspot_scoring_fields.sql
sql/004_create_raw_hotspots.sql
```

新建数据库仍可直接执行 `sql/001_init_schema.sql`。

本地 dry-run：

```bash
make hotspots-aggregate-mock
make hotspots-aggregate-dry
```

n8n 推荐生产增强 workflow：

```text
n8n/workflow_daily_with_hotspot_aggregation.json
```

当前 scoring 是可解释的规则分，适合先稳定数据流。后续可以用 Gemini/LLM 做语义质量、内容安全、商业转化潜力的高级评分，但默认仍应保留 rule-based fallback。

## v1.5 Real API E2E Trial

v1.5 用真实 MediaCrawler + DeepSeek 跑最小生产链路：

```text
MediaCrawler real hotspots
↓
aggregation and scoring
↓
hotspots
↓
DeepSeek topics
↓
DeepSeek content packages
↓
local compliance review
↓
mock image assets
↓
ready publish packages
↓
dashboard
```

本地 `.env` 需要配置这些变量，但不要把真实值写入 Git、README、SQL、测试或日志：

```env
SUPABASE_URL=
SUPABASE_SERVICE_ROLE_KEY=
DEEPSEEK_API_KEY=
DEEPSEEK_REQUEST_TIMEOUT_SECONDS=180
DEEPSEEK_USE_RESPONSE_FORMAT=true
DEEPSEEK_THINKING_ENABLED=true
DEEPSEEK_REASONING_EFFORT=max
QUIZ_GENERATION_DEFAULT_MODE=preview
QUIZ_GENERATION_MODEL=deepseek-v4-flash
QUIZ_PREVIEW_MODEL=deepseek-v4-flash
QUIZ_FINAL_MODEL=deepseek-v4-pro
QUIZ_PREVIEW_JOB_TIMEOUT_SECONDS=300
QUIZ_FINAL_JOB_TIMEOUT_SECONDS=1200
LLM_STAGE_TIMEOUT_SECONDS=90
LLM_STAGE_MAX_RETRIES=1
MEDIACRAWLER_INGEST_API_TOKEN=
MEDIACRAWLER_PROJECT_DIR=external/MediaCrawler
MEDIACRAWLER_OUTPUT_DIR=data/mediacrawler/xhs
IMAGE_PROVIDER=mock
```

已有 Supabase 数据库还需要先执行：

```text
sql/003_add_hotspot_scoring_fields.sql
```

先检查 readiness，不调用外部 API：

```bash
make real-readiness
```

真实试跑会调用 MediaCrawler 和 DeepSeek，默认 limit 为 3：

```bash
make real-e2e
```

成功后打开：

```text
http://localhost:8000/dashboard
```

注意：真实试跑不会调用 OpenAI Image、Gemini 或 Nano Banana，`IMAGE_PROVIDER` 应保持 `mock`。系统仍然不会自动发布小红书。

## v1.6 Workflow Idempotency and Resume

v1.5 真实 E2E 已验证：MediaCrawler → hotspots → DeepSeek topics/content → review → mock assets → ready publish packages → dashboard。

v1.6 增加资产幂等和可恢复试跑：

- `content_package_id + asset_type=cover` 默认只生成一次。
- 如果已有 cover asset，`/assets/generate-cover` 会复用并把 content package 推进到 `asset_created`。
- `force=true` 才会重新生成封面。
- `/workflow/run-daily` 的 assets 阶段默认使用幂等逻辑，并在 summary 返回 `reused_assets`、`skipped_existing_assets` 和 `failed_steps`。
- E2E 脚本支持跳过 MediaCrawler 或 LLM，用于补跑后半段。

安全补跑真实 E2E 后半段：

```bash
source .venv/bin/activate
python scripts/run_real_e2e_trial.py --yes-call-real-api --resume --skip-collection
```

只补跑审核、mock asset、ready/dashboard 检查，不触发 DeepSeek：

```bash
source .venv/bin/activate
python scripts/run_real_e2e_trial.py --yes-call-real-api --resume --skip-collection --skip-llm
```

强制重新生成封面：

```bash
curl -X POST "http://localhost:8000/assets/generate-cover?limit=3&force=true"
```

以上流程不会自动发布小红书。

## GitHub 初次提交建议

当前仓库不自动添加远程、不自动 push。首次提交前建议：

```bash
git status
grep -R "sk-" . --exclude-dir=.git --exclude=.env --exclude-dir=.venv
git add .
git commit -m "Initialize xhs AI content workflow"
```

确认 `.env`、`.venv/`、`storage/`、`__pycache__/` 和日志文件未进入 Git。

## API key 安全

- 不要把任何 API key 写入代码、README、SQL、测试或日志。
- 不要提交 `.env`。
- 不要在 issue、PR、截图或终端输出中展示 key。
- 提交前可运行：

```bash
grep -R "sk-" . --exclude-dir=.git --exclude=.env --exclude-dir=.venv
```

## 新增 API

- `POST /assets/generate-cover?limit=3&force=false`
- `GET /publish-packages/ready?limit=5`
- `POST /metrics/insert`
- `POST /strategy/review`
- `POST /workflow/run-daily`
- `POST /workflow/run-feedback-loop`

保留 v0.1 API：

- `GET /health`
- `POST /hotspots/seed`
- `POST /topics/generate-from-hotspots`
- `POST /content/generate`
- `POST /content/review`

## 真实图像 API 接入方式

本地默认：

```env
IMAGE_PROVIDER=mock
```

接 OpenAI 图像：

```env
IMAGE_PROVIDER=openai
OPENAI_API_KEY=
OPENAI_IMAGE_MODEL=gpt-image-2
```

接 Nano Banana 类 HTTP 图像服务：

```env
IMAGE_PROVIDER=nano_banana
NANO_BANANA_API_KEY=
NANO_BANANA_BASE_URL=
```

不要把任何 API key 写入代码、README 或 SQL。
