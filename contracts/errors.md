# 错误约定

统一响应见 events/error.schema.json。不可见资源统一返回 NOT_FOUND。SSE 每 15 秒发注释心跳，按 runId 与递增 seq 去重。携 Last-Event-ID 续传时重新鉴权。done、error 互斥且必须终止流。

| HTTP | code | 可重试 |
|---|---|---|
|400|INVALID_INPUT|否|
|401|UNAUTHENTICATED|否|
|403|FORBIDDEN|否|
|404|NOT_FOUND|否|
|409|IDEMPOTENCY_CONFLICT / STALE_ATTEMPT|否|
|413|FILE_TOO_LARGE|否|
|503|UNAVAILABLE|是|
|504|TIMEOUT|是|
|409|TARGET_REQUIRED / INCOMPLETE_BATCH / INVALID_CITATION|否|
|503|INDEX_UNAVAILABLE / INDEX_WRITE|是|

M1 的所有 /api 写请求（含登录）都必须发送 X-DocForge 头，值为 1。会话使用 SameSite=Strict 的 HttpOnly Cookie。Worker 与在线服务的 Bearer 密钥分开配置。claim 续租时沿用 attemptId，CHUNKING 上报 pages，终止或重试时上报 reason。每批的 digest 是按提交字段顺序序列化的无空白 UTF-8 JSON 块数组的 SHA-256，清单的 digest 对逗号连接的块 ID 计算。批号从 0 开始。Java 对 Worker 的临时读授权有效期为 90 秒。

内部检索返回 evidenceIds 和 evidence 数组，元素包含 evidenceId、text。Python 通过内部 SSE 的 result 帧返回单条摘录和来源 ID、空对象（依据不足）或 error。Java 重新检查后才向 Web 发送公开事件。模型不可用时由 Java 发送 degraded，引用卡片只展示授权的关键词命中。
