# Daily Content Pipeline Workflow

## 目标

这个 workflow 固定 v0.4 的 n8n 调度契约：n8n 只触发 FastAPI、获取人工发布包、通知人工审核。内容生成、合规审核、图像生成、策略复盘都留在 FastAPI service 层。

## 节点列表

1. `Schedule Trigger`
2. `GET /health`
3. `IF health ok`
4. `POST /workflow/run-daily`
5. `IF daily run ok`
6. `GET /publish-packages/ready`
7. `IF has ready packages`
8. `Manual Review Notification Placeholder`
9. `No Ready Packages`
10. `Error Notification Placeholder`

## HTTP Request 契约

### GET /health

- Method: `GET`
- URL: `{{ $env.APP_BASE_URL }}/health`
- Body: none
- Expected response:

```json
{"ok": true, "data": {"status": "ok"}, "error": null}
```

### POST /workflow/run-daily

- Method: `POST`
- URL: `{{ $env.APP_BASE_URL }}/workflow/run-daily`
- Body: none
- Expected response:

```json
{"ok": true, "data": {"topics": {}, "content": {}, "review": {}, "assets": {}, "auto_publish": false}, "error": null}
```

### GET /publish-packages/ready

- Method: `GET`
- URL: `{{ $env.APP_BASE_URL }}/publish-packages/ready?limit=5`
- Body: none
- Expected response:

```json
{"ok": true, "data": [], "error": null}
```

`data` 有内容时进入人工审核通知；为空时进入 no-op summary。

## APP_BASE_URL 配置

推荐在 n8n 环境变量里配置：

```text
APP_BASE_URL=http://host.docker.internal:8000
```

本机安装 n8n 时：

```text
APP_BASE_URL=http://localhost:8000
```

n8n Docker 访问宿主机 FastAPI 时：

```text
APP_BASE_URL=http://host.docker.internal:8000
```

远程部署时使用你的公网或内网 API 地址。

## 为什么 n8n 不做复杂业务逻辑

n8n 负责调度、重试、通知和人工审核入口。复杂业务逻辑留在 FastAPI service 层，原因是：

- 状态流转需要由数据库和后端统一控制。
- Provider 替换应该发生在后端，不应该散落在 n8n 节点里。
- 合规审核、图像生成、metrics、strategy_memory 都需要可测试的 Python 代码。
- n8n workflow 保持稳定后，后端可以独立迭代 provider。

## 人工审核通知接入

当前 JSON 使用 `Set` 节点作为占位，不绑定任何外部通知服务。后续可以替换为：

- 飞书 webhook
- Telegram bot
- Email

替换时只传递 publish package 摘要和人工审核入口，不在通知中展示任何 API key。

## 常见错误

### FastAPI 没启动

`GET /health` 失败。先运行：

```bash
make run
```

### Supabase/DeepSeek 未配置

`POST /workflow/run-daily` 可能返回 `ok=false`。完整内容生成链路需要配置 Supabase 和 DeepSeek。

### /workflow/run-daily 返回 error

查看 FastAPI 终端日志，优先检查数据库 schema、Supabase 配置、DeepSeek 配置和内容状态。

### /publish-packages/ready 为空

这是允许状态，表示当前没有 `asset_created` 的内容包。可先检查 content package 是否通过 review 并生成 asset。
