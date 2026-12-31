# DocForge

管理员可上传 PDF、DOCX 和 XLSX。员工可在授权范围内提问，点击引用打开 PDF 对应页，或查看 Word 段落和 Excel 单元格位置。当前实现覆盖 M0、M1、[M2](docs/M2.md)、[M3 差旅问答与试算](docs/M3.md) 和 [M4 可靠性与交付](docs/M4.md)。参见 [M1 演示与真实模型配置](docs/M1.md)、[开发计划](DocForge-开发计划.md) 和 [合成数据规格](DocForge-测试数据集设计.md)。

## 首次运行

从仓库根目录使用 PowerShell 7.2+。需要 Git、JDK 21、Maven 3.9、Node 24、npm 11、Python 3.12、Docker Linux 引擎和 Compose v2 或更高版本。首次安装需访问 PyPI、npm、Maven 和镜像仓库。Windows 实测版本见 [M0 记录](docs/M0.md)。

```powershell
# 如默认 python 不为 3.12，请在第一行使用实际的 Python 3.12 可执行文件路径
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r ai/requirements.lock
npm ci --prefix web
.\scripts\doctor.ps1
.\scripts\fixtures.ps1 -Action build
.\scripts\app.ps1 -ModelMode mock
```

Linux 使用 .venv/bin/python 安装依赖。看到 DocForge ready 后打开 [本地工作台](http://127.0.0.1:5173)。用 .env.accounts 中的 A-admin 上传 D01，退出后用 A-001 提问「住宿费按什么规则报销」，点击引用可打开第 3 页。首次启动会生成各账号密码，勿提交或分享该文件。Ctrl+C 停止应用。

## 扫描件和混合检索

安装锁定依赖后，Worker 默认对缺少文本层的页面执行本地中文 OCR。管理员可筛选待复核任务、重跑失败页，并在上传时填写生效日、失效日（不含）和修订号。Word 和 Excel 使用解析得到的结构化原文预览。

从仓库根目录运行 `pwsh -File scripts/bge.ps1` 可安装并校验量化检索模型。启动应用前设置 `$env:DF_STRATEGY='hybrid'`，也可以选择 `bm25` 或 `rerank`。未安装权重时默认使用 BM25。旧文档补向量、加工模型配置及 M2 验收见 [M2 说明](docs/M2.md)。

## 个人差旅试算

[演示步骤和限制](docs/M3.md) 列出了 D01～D05 上传时需要填写的日期和修订号。A-001 可以先问「上海二档住宿限额」，再问「那我上个月去上海的两晚还能报多少」。业务时钟固定为 2026 年 6 月 15 日。每晚金额、已报费用和可执行规则都来自模拟业务库。

## 自动验收

先关闭手动启动的四个应用进程。M1 需要 Chrome，默认通过 Playwright Core 启动无头浏览器。已安装 Edge 的机器可先执行 `$env:DF_BROWSER='msedge'`。

```powershell
.\scripts\verify.ps1 -Stage M0
.\scripts\verify.ps1 -Stage M1 -ModelMode mock
# 按 docs/M1.md 启动并配置真实模型后执行
.\scripts\verify.ps1 -Stage M1 -ModelMode live
# M3 先按 docs/M3.md 准备模型，关闭手动启动的模型服务
.\scripts\verify.ps1 -Stage M3 -ModelMode live
```

M1 累积执行 M0 的环境、构建、合成数据、契约、进程及容器持久化检查，然后运行浏览器和接口回归。验收会重启专用依赖并短暂停止测试队列，保留容器及卷。各阶段在 reports/阶段/UTC运行编号/ 下生成 summary.json，记录命令、代码基线、数据摘要和各项结果。必测项失败或跳过时返回非零。CI 在 push 和 PR 执行 M1 模拟验收。

## 单独生成数据

只需安装 Python 依赖。在 PowerShell 中运行

```powershell
.\scripts\fixtures.ps1 -Action build
.\scripts\fixtures.ps1 -Action verify
.\.venv\Scripts\python.exe -m pytest -q fixtures/tests ai/tests
```

生成器先在独立目录校验，再替换 fixtures/generated。manifest.json 的 files 是上传白名单，按场景选取其中的文件。禁止整目录上传、上传清单、业务种子或评测题。跨次构建比较 contentDigest，单次校验同时检查文件 SHA-256。D06 人工核对原文在 fixtures/generators/templates.py 的 SCAN，源稿只存在内存。B01～B04 位于 fixtures/spec/business。固定时钟由 documents.yaml 提供。

## M4 故障回归与复演

[60 题评测、压测与限制](docs/M4-results.md) · [模型调度压测对比](docs/model-scheduling.md) · [运行和恢复手册](docs/M4.md)

按 [M3](docs/M3.md) 准备本地权重。以下命令应生成 faults.json、spans.jsonl、scorecard.md 和 load.json。mock 仅检查功能，不计真实模型性能。真实验收改用 live，耗时较长。常规运行不访问封存题。

```powershell
.venv/Scripts/python.exe -m pip install --target .tools/m4 -r infra/observe-requirements.txt
pwsh -File scripts/verify.ps1 -Stage M4 -ModelMode mock
```

在 reports/M4 最新目录查 summary.json 的 failed、skipped，再对照 [恢复手册、观测命令与五分钟演示](docs/M4.md)。

## 仅启动依赖

```powershell
.\scripts\start.ps1 -Profile local
```

脚本首次在本机 .env 生成随机密码。仅监听回环地址，MySQL 13306、MinIO 19000、ES 19200、RabbitMQ 15672、Redis 16379。ES 与 Redis 仅供本地合成测试，勿暴露到公网。MinIO 使用固定的 Bitnami Legacy 镜像，仅供本地开发。停止基础服务并保留卷可执行

```powershell
docker compose --env-file .env -f infra/compose.yaml stop
```

## 模型与排障

- ai/shared/models.py 的离线生成、向量和排序只用于联调。models-live.json 单独记录 HTTP 探测。默认 MODEL_MAX_CALLS=0，不产生模型调用。未配置标记 missing_config，M0 允许该结果。
- 真实探测需在 .env 配置 MODEL_BASE_URL（含版本前缀）、三个模型 ID、可选 API Key 和调用上限。按生成、向量、重排顺序分别请求 chat/completions、embeddings、rerank，最多各一次。默认超时 10 秒、输入上限 512 字符、生成上限 8 token，预期向量维度 1024。调用数不等于金额预算，计费上限需在供应商侧另设。仅用合成短句。可单独执行 `.\.venv\Scripts\python.exe -m ai.shared.models`。
- 端口已占用时先用 doctor 和 `docker compose --env-file .env -f infra/compose.yaml ps` 确认归属。依赖启动后五个映射端口显示占用属正常。若 Java 降级，先检查 8000，再检查 8080 和 5173。
- Docker 连接失败时检查 Desktop Linux 引擎和当前用户权限。ES 未就绪时检查容器内存及系统 vm.max_map_count。已有卷须沿用初始化时的 .env。不要把凭据、原始容器日志或测试输出提交到仓库。
- fixtures 校验失败时查看报错 ID 和人工锚点，关闭正在打开的 Office 文件，移出额外文件后重新构建。业务日期按 Asia/Shanghai 解释，区间左闭右开。
- 未来接口以 contracts/openapi.yaml 和 contracts/events 为准。M0 种子题在 evals/dev.jsonl，M2 检索对照使用 evals/m2-dev.jsonl。每类前五题开发、后五题封存，正式验收前按数据集设计第 4 节冻结独立题库、语料、提示词和评分器。
