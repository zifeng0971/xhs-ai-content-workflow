# Resume Bullets

## 中文

- 基于 FastAPI、n8n、Supabase/PostgreSQL、DeepSeek API 和 OpenAI Image Provider 构建 API-first 的 AI 内容自动化增长系统原型。
- 实现热点录入、选题生成、结构化内容生成、合规审核、mock/OpenAI 图像素材生成、人工发布队列、metrics 回收、strategy_memory 更新与下一轮选题生成闭环。
- 设计 Provider 抽象层，支持 mock/OpenAI/Nano Banana 图像 Provider 可替换；本地测试默认使用 mock provider，避免真实 API 成本和外部依赖阻塞。
- 将 n8n 定位为轻量调度层，复杂业务逻辑保留在 FastAPI service 层，保证工作流稳定且后端能力可测试。
- 构建本地 demo dashboard，展示内容状态、发布包、metrics、strategy_memory 和 next topics，便于调试与项目演示。

## English

- Built an API-first AI content automation prototype with FastAPI, n8n, Supabase/PostgreSQL, DeepSeek API, and an OpenAI Image Provider.
- Implemented a closed workflow covering hotspot ingestion, topic generation, structured content generation, compliance review, mock/OpenAI image asset generation, human review queue, metrics ingestion, strategy_memory updates, and next-topic generation.
- Designed a provider abstraction layer for swappable mock/OpenAI/Nano Banana image providers, with mock as the default local testing path to avoid external API cost and availability blockers.
- Kept n8n as a lightweight scheduler while preserving business logic in FastAPI services for testability and stable workflow contracts.
- Added a local demo dashboard to visualize content status, publish packages, metrics, strategy memory, and next topics for debugging and stakeholder demos.
