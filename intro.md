# DocForge 项目架构与多智能体协作详解

DocForge 是一个面向企业文档的知识库构建与问答平台。它以检索增强生成（RAG）为基础，通过多智能体协作和业务工具调用，把文档里的制度与业务系统中的个人记录结合起来。

下列三个问题体现了系统逐层增加的能力。

| 用户问题 | 所需能力 |
| --- | --- |
| 住宿费按照什么规则报销？ | 检索制度、摘录原文、标注出处 |
| P6 员工去上海住宿限额是多少？ | 联合检索职级映射与限额表 |
| 我上个月去上海住了两晚，还能报销多少钱？ | 并行查询制度与业务记录、核算金额、验证证据 |

本文根据仓库源码和设计文档整理。文中的六个 Agent 表示逻辑角色，具体实现包括模型调用、普通函数和 Java 业务服务。想先理解多智能体协作，可以直接阅读[第四节](#agents)、[第七节](#graph)和[第八节](#example)。

## 一、系统整体架构

DocForge 可以划分为五个逻辑层次。

```mermaid
flowchart TB
    U["用户 / 知识库管理员"]
    subgraph L1["① 用户交互层"]
        WEB["Vue 3 + TypeScript"]
    end
    subgraph L2["② Java 业务服务层"]
        AUTH["身份认证与权限控制"]
        DOC["文档与版本管理"]
        RUN["会话与任务管理"]
        SEARCH["知识检索与索引服务"]
        MCP["MCP 业务工具服务"]
        CHECK["证据校验与审计"]
    end
    subgraph L3["③ Python 智能编排层"]
        SUP["Supervisor"]
        RET["Retrieval Agent"]
        TOOL["Tool Agent"]
        ANS["Answer Agent"]
    end
    subgraph L4["④ Python 离线知识加工层"]
        PARSE["文档解析与 OCR"]
        BUILD["知识加工 Agent"]
        REVIEW["质量评估 Agent"]
        EMB["可选向量化"]
    end
    subgraph L5["⑤ 基础设施与模型层"]
        DB[("MySQL")]
        ES[("Elasticsearch")]
        MINIO[("MinIO")]
        MQ["RabbitMQ"]
        REDIS[("Redis")]
        MODEL["LLM / Embedding / Reranker"]
    end
    U --> WEB
    WEB --> RUN
    WEB --> DOC
    RUN --> AUTH
    RUN --> SUP
    SUP --> RET
    SUP --> TOOL
    RET --> ANS
    TOOL --> ANS
    RET --> SEARCH
    TOOL --> MCP
    ANS --> CHECK
    DOC --> MQ
    DOC --> MINIO
    MQ --> PARSE
    PARSE --> BUILD --> REVIEW --> EMB
    EMB --> SEARCH
    SEARCH --> ES
    MCP --> DB
    CHECK --> DB
    SUP -.-> MODEL
    EMB -.-> MODEL
```

实际运行时主要有四个应用进程。模型服务与数据库、消息队列等依赖另行部署。

| 应用 | 技术栈 | 核心职责 |
| --- | --- | --- |
| Web | Vue 3、TypeScript | 文档上传、聊天、引用预览 |
| Java Backend | Spring Boot、Spring AI | 业务管理、鉴权、检索、工具执行 |
| Python AI API | FastAPI、LangGraph | 意图识别、任务编排、智能问答 |
| Python Worker | Python、PyMuPDF、OCR | 文档解析、切分、质量检查、向量化 |

离线 Worker 单独运行，避免耗时的 OCR 与向量化占用在线问答进程。六个 Agent 共用代码和基础设施，无需分别部署六个服务。启动步骤见 [README](README.md)，基础设施配置见 [infra/compose.yaml](infra/compose.yaml)。

## 二、项目目录与模块划分

以下目录从包含 README.md 的仓库根目录开始，列出与主流程相关的文件。

```text
DocForge/
├── web/src/
│   ├── App.vue                  主工作台
│   ├── Preview.vue              原文与引用预览
│   └── network.ts               网络请求
├── backend/src/main/java/io/docforge/
│   ├── Accounts.java            账号管理
│   ├── Documents.java           文档管理
│   ├── Builds.java              知识库构建任务
│   ├── Runs.java                问答任务与 SSE
│   ├── SearchIndex.java         检索与索引
│   ├── Travel.java              差旅 MCP 工具
│   ├── EvidenceChain.java       多跳证据链校验
│   └── JointEvidence.java       联合证据校验
├── ai/
│   ├── api/
│   │   ├── main.py              FastAPI 入口
│   │   ├── workflow.py          多智能体编排核心
│   │   ├── qa.py                问答与模型调用
│   │   ├── tools.py             MCP 工具客户端
│   │   ├── joint.py             联合检索
│   │   ├── multihop.py          多跳推理
│   │   ├── routing.py           二次路由
│   │   ├── phrasing.py          问题表达处理
│   │   ├── scheduling.py        模型调度
│   │   └── breakers.py          熔断机制
│   ├── worker/
│   │   ├── build.py             构建主流程
│   │   ├── office.py            Word、Excel 解析
│   │   ├── scan.py              OCR
│   │   └── quality.py           切分规划与质量评估
│   ├── shared/
│   │   ├── models.py            模型公共能力
│   │   └── retrieval.py         检索公共能力
│   └── tests/                   Python 测试
├── contracts/                   接口与事件契约
├── infra/                       Docker 和监控基础设施
├── fixtures/                    模拟文档与业务数据
├── evals/                       评测
├── scripts/                     启动和验收脚本
├── tests/                       系统集成测试
└── docs/                        各阶段设计与验收文档
```

初次阅读时，先抓住三个入口。

- [workflow.py](ai/api/workflow.py) 说明智能体如何协作。
- [Runs.java](backend/src/main/java/io/docforge/Runs.java) 说明一次问答如何发起、校验和返回。
- [Travel.java](backend/src/main/java/io/docforge/Travel.java) 说明业务工具如何获取记录、核对规则和计算金额。

## 三、Java 与 Python 如何分工

Java 管理业务事实和执行权限。Python 负责语义理解、证据选择和任务规划。以一次差旅试算为例，Java 既是问答请求的入口，也向 Python 提供受控的检索和工具接口。

```mermaid
sequenceDiagram
    participant U as 用户
    participant J as Java Backend
    participant P as Python AI
    participant L as 大模型
    participant E as Elasticsearch
    participant M as Java MCP 工具
    U->>J: 提交问题
    J->>J: 身份验证、创建 Run、生成授权
    J->>P: 问题、上下文、授权引用、截止时间
    opt live 模式
        P->>L: 从注册计划中选择
        L-->>P: 结构化计划
    end
    par 查询制度
        P->>J: /internal/search
        J->>E: 带权限条件检索
        E-->>J: 文档片段
        J-->>P: 已授权证据
    and 查询业务记录
        P->>M: tools/call
        M-->>P: 本人行程与报销记录
    end
    P->>J: 补充查询职级映射
    J-->>P: 映射证据
    P->>M: estimate_lodging
    M-->>P: 结果与调用 ID
    P-->>J: 工具调用 ID 与执行轨迹
    J->>J: 校验权限、证据及结果
    J-->>U: SSE 返回答案和引用
```

### 3.1 Java 负责业务控制

[Runs.java](backend/src/main/java/io/docforge/Runs.java#L145) 接收会话下的新问题，创建一次运行（Run），并向 Python 的 `/internal/runs/stream` 发送请求。检索由 Java 执行权限过滤，差旅工具由 Java 根据当前运行确定用户身份。

| 模块 | 职责 |
| --- | --- |
| Accounts、Documents、Builds | 用户、租户、文档版本与构建生命周期 |
| Runs | 问答执行、进度、取消、结果校验与 SSE 事件 |
| SearchIndex | 索引与检索 |
| Travel | 差旅数据查询、报销计算 |
| EvidenceChain、JointEvidence | 多跳证据及联合证据验证 |

### 3.2 Python 负责智能决策

[qa.py 的 stream()](ai/api/qa.py#L214) 检查服务令牌与截止时间，创建内部 HTTP 客户端，再调用 `run_graph()`。Python 负责意图识别、问题改写、检索策略选择、任务编排、工具调用、模型推理和异常降级。

### 3.3 两者如何传递结果

Python 可以决定查询员工的住宿记录，用户身份由 Java 根据运行授权解析。Python 通过内部接口上报进度，最终返回一个结果事件。Java 校验并保存答案、引用和业务结果，浏览器通过 [SSE 接口](backend/src/main/java/io/docforge/Runs.java#L698) 接收事件。事件格式见 [contracts/events](contracts/events/)。

<a id="agents"></a>

## 四、多智能体总体架构

[总体设计文档](DocForge%20—%20企业级多智能体知识库构建与问答平台.md)定义了六个智能体角色，其中两个负责离线知识加工，四个负责在线问答。

```mermaid
flowchart TB
    subgraph OFF["离线知识构建系统"]
        D["原始文档"] --> A1["① 知识加工 Agent"]
        A1 --> A2["② 质量评估 Agent"]
        A2 -->|通过| KB[("企业知识库")]
        A2 -->|异常| REVIEW["修复或人工复核"]
    end
    subgraph ON["在线多智能体问答系统"]
        Q["用户问题"] --> A3["③ Supervisor"]
        A3 --> A4["④ Retrieval Agent"]
        A3 --> A5["⑤ Tool Agent"]
        A4 --> A6["⑥ Answer Agent"]
        A5 --> A6
        A6 --> RESULT["答案与证据"]
    end
    KB --> A4
    BUSINESS[("企业业务系统")] --> A5
```

| Agent | 核心职责 | 主要实现位置 |
| --- | --- | --- |
| 知识加工 Agent | 选择文档切分策略 | `worker/quality.py` |
| 质量评估 Agent | 判断文档加工质量 | `worker/quality.py` |
| Supervisor | 意图判断、计划选择、任务组织 | `api/workflow.py` |
| Retrieval Agent | 获取制度、规则及知识证据 | `qa.py`、`multihop.py`、`workflow.py` |
| Tool Agent | 获取本人业务数据、调用计算工具 | `tools.py`、`workflow.py` |
| Answer Agent | 组织答案、绑定证据、说明信息缺口 | `qa.py`、`workflow.py`、`Runs.java` |

这种协作方式由 Supervisor 集中调度，专业分支并行执行，LangGraph 通过共享状态和任务依赖组织结果。模型可以参与判断，程序负责控制计划范围、执行预算和权限。

## 五、离线知识构建的两个 Agent

### 5.1 知识加工 Agent

核心代码见 [build.py](ai/worker/build.py) 和 [quality.py](ai/worker/quality.py)。

企业文档中既有制度条款，也有跨页表格、扫描件和包含合并单元格的 Excel。如果按固定字数切分，表头可能与数据分离。例如一份 PDF 跨两页展示下表。

```text
第 2 页
城市       二档住宿限额（元/晚）
北京       600

第 3 页
上海       500
广州       450
```

单独检索第三页时，读者无法判断 500 和 450 指什么。针对这类异常，`quality.py` 中的 `propose()` 可以调用加工模型，返回受约束的切分建议。

```json
{
  "strategy": "rows",
  "overlap": 1
}
```

这表示按表格行切分，保留上一行上下文。程序从相邻原文恢复表头，执行切分并记录来源位置。未配置 `DF_PROCESS_MODEL` 或模型输出不符合约束时使用规则方案。

### 5.2 质量评估 Agent

[repair()](ai/worker/quality.py#L43) 检查相邻页面能否提供有效表头、单位，以及数据列数能否匹配。模型可以返回形如 `{"repair": true}` 的建议，程序只接受与规则判断一致的修复决策。

```mermaid
flowchart TD
    A["管理员上传文档"] --> B["Java 创建构建任务"]
    B --> C["RabbitMQ"]
    C --> D["Python Worker"]
    D --> E{"文件类型"}
    E -->|PDF| F["文本提取 / OCR"]
    E -->|DOCX 或 XLSX| G["结构化解析"]
    F --> H["跨页表格检查与切分"]
    H --> I["质量评估与定位检查"]
    G --> J["来源与结构校验"]
    I --> J
    J --> K{"质量是否合格"}
    K -->|否| L["NEEDS_REVIEW 人工复核"]
    K -->|是| M["补充元数据"]
    M --> N["可选向量化"]
    N --> O["Java 接收批次并建立索引"]
```

当前跨页表格只允许一次受控修复。无法可靠恢复原文时，任务进入 `NEEDS_REVIEW`，保留原件和异常位置。通过检查后，Worker 补充文档来源、修订号、生效日、失效日等元数据，按配置生成向量并分批提交。

## 六、在线问答的四个 Agent

### 6.1 Supervisor 任务调度智能体

核心代码见 [workflow.py 的 run_graph()](ai/api/workflow.py#L105)。Supervisor 判断用户意图、选择计划、校验依赖、创建工作流，并记录执行轨迹。

#### 第一步，识别意图

[route()](ai/api/workflow.py#L47) 首先用规则区分四类意图。

| 路由 | 示例 | 执行方式 |
| --- | --- | --- |
| `hello` | 你好 | 直接返回提示 |
| `search` | 住宿费如何报销？ | 进入知识问答流程 `simple()` |
| `records` | 我之前报了多少？ | 业务记录查询图 |
| `estimate` | 我还能报销多少钱？ | 多分支协作图 |

虽然入口函数名为 `run_graph()`，只有后两条路径会构建 LangGraph。普通知识问答有独立的联合检索、多跳检索和基础 RAG 流程。

#### 第二步，选择任务计划

项目预先注册了两种业务计划。

```python
PLANS = {
    "policy+records>estimate": {
        "policy": [],
        "records": [],
        "estimate": ["policy", "records"]
    },
    "records": {
        "records": []
    },
}
```

字典的键是任务名称，值是前置依赖列表。`policy` 和 `records` 没有前置依赖，可以并行执行。`estimate` 必须等两个上游任务全部完成。这构成了有向无环图（DAG）。

```mermaid
flowchart TD
    S(("START")) --> P["policy 制度检索"]
    S --> R["records 业务记录查询"]
    P --> E["estimate 报销试算"]
    R --> E
    E --> A["answer 结果组织"]
    A --> Z(("END"))
```

如果仅查询已报金额，执行路径缩短为 `START → records → answer → END`。

#### 第三步，模型参与规划

真实模型模式 `DF_MODE=live` 下，Supervisor 提示模型在已报金额与剩余可报金额两种计划中选择，并要求返回 JSON。

```json
{
  "plan": "policy+records>estimate"
}
```

程序预先根据路由得到期望计划。模型选择不符、结果非法或服务不可用时，程序会改用期望计划并记录一次纠正。模型无法任意创建新的业务执行路径。

#### 第四步，校验计划

[validate()](ai/api/workflow.py#L32) 检查任务是否重复、是否超出预算、是否存在循环依赖或缺失依赖，并要求计划与已注册工作流匹配。例如，若 `policy` 依赖 `estimate`，同时 `estimate` 又依赖 `policy`，两个任务将互相等待，计划会被拒绝。

### 6.2 Retrieval Agent 检索智能体

主要代码见 [qa.py](ai/api/qa.py#L258)、[retrieval.py](ai/shared/retrieval.py) 和 [SearchIndex.java](backend/src/main/java/io/docforge/SearchIndex.java)。

#### 基础 RAG 检索

```mermaid
flowchart LR
    Q["用户问题"] --> R["问题改写"]
    R --> S["授权检索"]
    S --> B["BM25"]
    S --> V["可选向量召回"]
    B --> F["结果融合"]
    V --> F
    F --> RR["可选重排序"]
    RR --> E["候选证据"]
```

| 策略 | 原理 |
| --- | --- |
| `bm25` | 关键词匹配 |
| `hybrid` | 结合关键词与向量召回 |
| `rerank` | 混合检索后进一步重排序 |

默认策略为 BM25。安装相关权重后，可在启动应用前通过 PowerShell 切换策略。

```powershell
$env:DF_STRATEGY='hybrid'
```

#### 联合检索

例如用户问「P6 员工去上海，每晚住宿限额是多少？」。回答需要两类证据。

```text
职级映射文档 D05    P6 → 二档
                       ↓
住宿限额表          上海 + 二档 → 500 元/晚
                       ↓
结论                P6 员工上海住宿限额为 500 元/晚
```

[joint.py](ai/api/joint.py) 组装联合证据，[JointEvidence.java](backend/src/main/java/io/docforge/JointEvidence.java) 验证并推导展示事实。具体限额还取决于制度的有效日期。

#### 多跳检索

一个问题需要通过中间线索继续查找其他文档时，[multihop.py](ai/api/multihop.py) 可以在真实模型模式下让模型参与检索规划、证据选择和完整性判断。

```text
原始问题 → 第一跳检索 → 中间线索 → 后续检索 → 目标证据 → 证据链验证
```

[简单问答入口](ai/api/qa.py#L258) 先尝试联合检索，再判断是否适用多跳检索，最后进入常规检索。特定条件下，首次回答证据不足还可通过 [routing.py](ai/api/routing.py) 提取线索，复用第一次检索结果转入多跳流程。多跳证据链由 [EvidenceChain.java](backend/src/main/java/io/docforge/EvidenceChain.java) 进一步校验。

#### 差旅试算中的制度检索

差旅工作流中的 [policy 节点](ai/api/workflow.py#L200) 按业务日期执行两次检索。

```python
items = search(
    "住宿 第8条 每晚取实际支出与适用限额的较小值 超额部分不跨晚冲抵",
    day
)
items += search("上海 二档 每晚 住宿限额", day)
```

两次查询分别获取住宿报销规则和上海二档限额。后续 `estimate` 节点再补充检索职级映射。这里的检索词针对演示业务预先设定，其他城市和档位需要扩展相应逻辑。

### 6.3 Tool Agent 工具智能体

[tools.py](ai/api/tools.py) 中的 TravelClient 使用 MCP（Model Context Protocol）调用 [Travel.java](backend/src/main/java/io/docforge/Travel.java) 提供的业务工具。

```mermaid
flowchart LR
    subgraph PY["Python AI"]
        T["Tool Agent"] --> C["TravelClient / MCP Client"]
    end
    subgraph JAVA["Java Backend"]
        S["Spring AI / MCP Server"] --> AUTH["身份及参数校验"]
        AUTH --> EXEC["业务工具执行"]
    end
    C -->|"HTTP /mcp · JSON-RPC"| S
    EXEC --> DB[("MySQL")]
    EXEC --> AUDIT["工具调用审计"]
    EXEC --> C
```

| 工具名称 | 功能 |
| --- | --- |
| `list_my_trips` | 查询本人出差行程 |
| `list_my_claims` | 查询指定行程的报销记录 |
| `get_my_profile` | 查询本人职级 |
| `estimate_lodging` | 住宿费试算 |

[records 节点](ai/api/workflow.py#L209) 的主要步骤可以简化为以下代码。

```python
tools = TravelClient(...)
rows = tools.call("list_my_trips")["record"]
trip = select_trip(rows, question)
claim = tools.call("list_my_claims", trip)
if path == "estimate":
    profile = tools.call("get_my_profile")
```

程序根据城市、日期和行程编号筛选候选记录。若无法确定唯一行程，节点会记录信息缺口。只查已报金额时可以省略职级查询。

工具请求的 `_meta` 携带本次运行的授权信息。

```json
{
  "runId": "本次任务ID",
  "traceId": "链路追踪ID",
  "grantRef": "本次运行授权引用"
}
```

需要指定行程的工具只接收形如 `{"tripId": "TR-001"}` 的业务参数。Python 检查工具白名单、服务端已公布的工具和行程编号格式。Java 根据未过期的运行授权确定用户，按租户和本人筛选记录。调用方无法自行指定其他员工身份或传入报销限额。

### 6.4 Answer Agent 回答智能体

**知识问答。** [generate() 和 verified()](ai/api/qa.py#L70) 要求基础问答模型选择证据并摘录原文。输出格式示意如下。

```json
{
  "evidence": 1,
  "answer": "每晚取实际支出与适用限额的较小值"
}
```

程序检查证据编号、答案类型和内容，要求非空回答出现在对应原文中。证据不足时可返回空结果，虚构编号或原文中不存在的内容会触发引用错误。原文匹配能确认出处，结论是否适用于用户场景仍需结合证据条件判断。

**业务试算。** [answer 节点](ai/api/workflow.py#L255) 成功时主要返回 `{"callId": "工具调用ID"}`。[Runs.java](backend/src/main/java/io/docforge/Runs.java#L451) 根据当前运行和调用 ID 读取成功的工具记录，重新验证引用权限与结果来源，再生成面向用户的金额说明。信息缺失时，节点返回提示，并尽可能附上可用制度条款。

<a id="graph"></a>

## 七、LangGraph 多智能体底层实现

[workflow.py](ai/api/workflow.py) 通过状态、节点和边解决三个问题。各任务如何共享数据？哪些任务可以同时执行？下游任务何时可以开始？

### 7.1 共享状态 State

```python
class State(TypedDict, total=False):
    plan: dict
    task_results: Annotated[dict, operator.or_]
    evidence: list
    missing_fields: Annotated[list, operator.add]
    remaining_budget: dict
    answer: dict
```

State 是本次图执行中各节点共享的工作记录。

| 字段 | 含义 | 示例 |
| --- | --- | --- |
| `plan` | 当前任务与依赖 | policy、records、estimate |
| `task_results` | 各节点执行结果 | 行程和已报金额 |
| `evidence` | 知识证据 | 制度条款、限额表 |
| `missing_fields` | 信息缺口 | 缺少行程、职级 |
| `remaining_budget` | 剩余执行预算 | 可补充检索一次 |
| `answer` | 最终输出 | callId 或提示信息 |

#### 为什么使用 Annotated？

LangGraph 通过 Reducer（状态合并函数）决定如何合并并行节点对同一个字段的更新。以下示例简化了业务记录结构。

```python
# policy 分支返回
{"task_results": {"policy": True}}

# records 分支返回
{"task_results": {"records": {"trip": "TR-001", "reimbursed": 300}}}

# 合并后
{
    "task_results": {
        "policy": True,
        "records": {"trip": "TR-001", "reimbursed": 300}
    }
}
```

`operator.or_` 合并字典，因此各分支使用独立的任务名作为键。`operator.add` 拼接缺失信息列表。`evidence` 没有配置并行合并函数，当前流程由 `policy` 先写入，再由下游 `estimate` 加入补充证据。

### 7.2 图节点 Node

| 节点 | 对应角色 | 功能 |
| --- | --- | --- |
| `policy` | Retrieval Agent | 检索制度和限额 |
| `records` | Tool Agent | 查询行程与报销记录 |
| `estimate` | 业务计算节点 | 补充证据并调用试算工具 |
| `answer` | Answer Agent | 汇总结果和缺失信息 |

Supervisor 在构图前完成路由和计划选择，因此图中没有单独注册名为 `supervisor` 的节点。一种逻辑角色可以涉及多个函数，一个节点也可以包含检索和工具调用两种操作。

### 7.3 图边 Edge

[节点注册与依赖构建](ai/api/workflow.py#L266) 由计划驱动。

```python
graph = StateGraph(State)
for name in plan:
    graph.add_node(name, {"records": records, "policy": policy, "estimate": estimate}[name])
graph.add_node("answer", answer)

for name, deps in plan.items():
    graph.add_edge(deps or START, name)
graph.add_edge(path, "answer")
graph.add_edge("answer", END)
```

对于试算计划，等价于建立以下五条连接。

```python
graph.add_edge(START, "policy")
graph.add_edge(START, "records")
graph.add_edge(["policy", "records"], "estimate")
graph.add_edge("estimate", "answer")
graph.add_edge("answer", END)
```

第三条连接最关键。上游节点列表表示一个汇合点，LangGraph 等待两个分支完成后，才会把合并后的状态交给 `estimate`。

### 7.4 图的编译与执行

```python
final = graph.compile().invoke(
    dict(
        plan=plan,
        remaining_budget={"supplement": 1},
        missing_fields=[],
        task_results={}
    )
)
```

```mermaid
flowchart TD
    A["创建 StateGraph"] --> B["注册节点与依赖"]
    B --> D["compile 编译"]
    D --> E["invoke 传入初始状态"]
    E --> F["policy"]
    E --> G["records"]
    F --> H["合并 State"]
    G --> H
    H --> I{"estimate 检查是否缺失业务信息"}
    I -->|否| J["补充证据并执行试算"]
    I -->|是| K["跳过试算"]
    J --> L["answer"]
    K --> L
    L --> M["返回最终状态"]
```

图在每次业务请求中创建并执行。Java 从会话记录中提供上一轮问题，Python 在满足条件时把补充的行程编号或日期与上轮问题合并。当前代码没有使用 LangGraph Checkpointer 跨轮持久化完整图状态。

<a id="example"></a>

## 八、完整案例：我上个月去上海的两晚还能报多少？

以下案例来自 [M3 差旅问答与试算](docs/M3.md)。演示业务时钟固定为 2026 年 6 月 15 日，因此「上个月」对应 2026 年 5 月。

### 8.1 创建运行任务

Java 接收用户问题，创建 Run，并向 Python 发送请求。下列 ID 与截止时间仅为示例。

```json
{
  "runId": "run-001",
  "traceId": "trace-001",
  "grantRef": "grant-001",
  "question": "那我上个月去上海的两晚还能报多少",
  "context": {
    "language": "zh",
    "previous": "上海二档住宿限额"
  },
  "deadline": "2026-06-15T10:00:55Z"
}
```

### 8.2 Supervisor 选择计划

「还能报」命中 `estimate` 路由，程序选择 `policy+records>estimate` 计划。计划通过校验后，制度检索与业务查询可以同时开始。

### 8.3 两个分支并行执行

```mermaid
flowchart TB
    S["Supervisor 任务规划"]
    subgraph LEFT["Retrieval Agent"]
        P1["检索住宿报销第 8 条"] --> P2["检索上海二档限额表"]
        P2 --> P3["每晚限额 500 元"]
    end
    subgraph RIGHT["Tool Agent"]
        T1["查询本人行程"] --> T2["查询逐晚住宿费用及已报金额"]
        T2 --> T3["查询职级"]
        T3 --> T4["实付 560、420 元，已报 300 元，职级 P6"]
    end
    S --> P1
    S --> T1
    P3 --> E["estimate 节点"]
    T4 --> E
    E --> SUP["补充检索 P6 对应二档"]
    SUP --> CALC["Java MCP 执行金额计算"]
    CALC --> ANSWER["Answer Agent 和 Java 结果校验"]
    ANSWER --> RESULT["预计还可报 620 元"]
```

| 制度检索分支 | 业务查询分支 |
| --- | --- |
| 每晚取实际支出与限额较小值 | 5 月 12 日实付 560 元 |
| 超额部分不能跨晚冲抵 | 5 月 13 日实付 420 元 |
| 上海二档每晚限额 500 元 | 住宿费已报 300 元，员工职级 P6 |

### 8.4 补充检索

[estimate 节点](ai/api/workflow.py#L227) 根据实际住宿日期补充检索职级映射。

```python
extra = search("P6 对应 二档 职级映射", actual)
```

至此具备三类制度证据，即住宿报销条款、上海二档限额表、P6 对应二档的职级映射。Java 还会核对证据是否来自可信版本，是否在住宿当天有效，以及表格金额是否与执行规则一致。

### 8.5 确定性计算

[Travel.java](backend/src/main/java/io/docforge/Travel.java#L187) 使用 `BigDecimal` 逐晚取实际支出与限额的较小值。

| 日期 | 实付金额（元） | 每晚限额（元） | 可计入金额（元） |
| --- | ---: | ---: | ---: |
| 5 月 12 日 | 560 | 500 | 500 |
| 5 月 13 日 | 420 | 500 | 420 |
| 合计 | 980 | 1000 | 920 |

```text
可报总额 = 各晚 min(实际支出, 当晚限额) 之和
剩余可报金额 = max(可报总额 - 已报住宿费, 0)

本例 = max(min(560, 500) + min(420, 500) - 300, 0)
     = 500 + 420 - 300
     = 620 元
```

第一晚超出限额的 60 元不能用第二晚剩余的额度抵扣。已报的 80 元交通费不计入住宿费核算。

### 8.6 返回最终答案

> 按本人行程逐晚核算，预计还可报 **620 元**。

用户可以展开本人行程查看逐晚核算明细与已报费用，也可以点击引用查看住宿制度第 8 条、Excel 限额表 C4 单元格和 P6 职级对应档位的原文。

## 九、多智能体系统如何控制执行范围

### 9.1 执行预算

| 限制项 | 当前实现 |
| --- | --- |
| 业务计划任务数量 | 最多 3 个，不含最终回答节点 |
| 知识检索次数 | 单次运行最多 3 次 |
| 业务补充检索 | 最多 1 次，计入总检索次数 |
| 模型计划纠正 | 计划不符时回退一次 |
| 工具范围 | 预注册工具白名单 |
| 执行时间 | 请求截止时间和 HTTP 超时控制 |
| 文档异常修复 | 跨页表格最多 1 次 |

### 9.2 信息缺失处理

节点发现信息不完整时，将原因写入 `missing_fields`。

| 状态 | 含义 |
| --- | --- |
| `NO_TRIP` | 没有找到符合条件的行程 |
| `MULTIPLE` | 存在多个候选行程 |
| `NEED_TIER` | 缺少员工职级 |
| `NO_RULE` | 缺少适用规则或有效证据 |
| `TOOL_UNAVAILABLE` | 工具不可用 |

如果用户有两次上海出差记录，系统无法确定是哪一次，就需要用户进一步指定行程。若上一轮是查询记录或试算，用户补充 `TR-001` 等符合格式的行程编号时，`run_graph()` 会合并两轮问题并重新执行任务。

### 9.3 降级处理

- 规划模型不可用时，使用预设计划。
- 向量模型不可用时，保留关键词检索能力并记录降级。
- 重排序模型不可用时，保留已有候选结果。
- 业务工具不可用时，停止对应试算并提示信息缺口。
- 引用无法验证时，拒绝使用该引用。

相关实现见 [breakers.py](ai/api/breakers.py)、[scheduling.py](ai/api/scheduling.py)、[qa.py](ai/api/qa.py) 和 [workflow.py](ai/api/workflow.py)。

### 9.4 可观测性

每次执行维护一份 `timeline`。下面是试算成功时的结构示意，实际调用次数、耗时和令牌数以运行记录为准。

```json
{
  "route": "estimate",
  "modelCalls": 1,
  "searches": 3,
  "replans": 0,
  "supplements": 1,
  "tools": [
    "list_my_trips",
    "list_my_claims",
    "get_my_profile",
    "estimate_lodging"
  ],
  "stages": {},
  "durationsMs": {},
  "tokens": {},
  "spans": [],
  "degraded": []
}
```

排查问题时，可先检查 `route` 和 `plan` 是否符合预期，再对照 `policyStart`、`policyEnd`、`recordsStart`、`recordsEnd` 判断两个分支是否存在时间重叠。最后查看 `durationsMs`、`spans` 和 `degraded` 定位耗时或降级环节。运行与恢复步骤见 [M4 手册](docs/M4.md)。

## 十、当前实现范围与限制

| 能力 | 当前实现情况 |
| --- | --- |
| 六个逻辑智能体角色 | 已有对应职责，部分由普通函数和规则实现 |
| LangGraph 状态图 | 用于查已报金额和差旅试算 |
| Supervisor 集中调度 | 规则路由与模型选择结合 |
| 任务依赖 DAG、并行执行、共享状态与 Reducer | 已实现 |
| MCP 工具调用 | 已实现四个模拟差旅工具 |
| 联合检索与多跳知识检索 | 已实现，独立于差旅任务图 |
| 补充检索与计划失败回退 | 已实现，次数受限 |
| 权限控制与证据验证 | 由 Java 服务端执行 |
| 任意任务动态拆解 | 当前限于预注册业务计划 |
| 多智能体自由对话、自主循环反思 | 当前未采用 |
| 跨轮持久化记忆 | 主要依赖 Java 会话记录 |
| 通用企业业务工具体系 | 当前主要落地模拟差旅场景 |

理解当前实现时，尤其要注意以下边界。

- Supervisor 从已注册计划中选择，规则路由决定预期计划。
- `policy` 使用预定义的差旅检索词，`records` 使用固定的工具调用流程。
- `estimate` 针对上海、P6、二档等演示规则实现，其他场景需要扩展检索与核算逻辑。
- 业务场景中的 `answer` 主要汇总调用结果或说明缺口，最终金额由 Java 读取并展示。

因此，DocForge 当前实现的是一个基于 LangGraph 的受控多智能体协作系统。检索分支和工具分支并行获取知识证据与业务事实，程序通过依赖关系和预算限制执行范围，最终由业务服务完成核算与验证。

## 十一、建议的源码阅读顺序

| 顺序 | 文件 | 重点理解 |
| --- | --- | --- |
| 1 | [总体设计文档](DocForge%20—%20企业级多智能体知识库构建与问答平台.md) | 六个 Agent 的职责划分 |
| 2 | [workflow.py](ai/api/workflow.py) | 计划、状态、节点、图边 |
| 3 | [tools.py](ai/api/tools.py) | Python 如何调用 MCP |
| 4 | [Travel.java](backend/src/main/java/io/docforge/Travel.java) | 业务工具如何执行 |
| 5 | [Runs.java](backend/src/main/java/io/docforge/Runs.java) | 一次问答的完整生命周期 |
| 6 | [qa.py](ai/api/qa.py) | 普通知识问答与模型调用 |
| 7 | [multihop.py](ai/api/multihop.py) | 多跳检索和证据推理 |
| 8 | [quality.py](ai/worker/quality.py) | 离线加工智能体 |
| 9 | [build.py](ai/worker/build.py) | 完整知识库构建流程 |
| 10 | [test_m3.py](ai/tests/test_m3.py) | 计划校验、路由与异常测试 |

## 十二、总结

```text
                   DocForge
                      │
         ┌────────────┴────────────┐
         │                         │
    离线知识构建                在线智能问答
         │                         │
    知识加工 Agent              Supervisor
         │                         │
    质量评估 Agent          ┌──────┴──────┐
         │                  │             │
    企业知识库 ─────→ Retrieval Agent   Tool Agent ← 企业业务系统
                            │             │
                            └──────┬──────┘
                                   │
                            业务计算与校验
                                   │
                              Answer Agent
                                   │
                           答案 + 引用 + 明细
```

- **RAG** 负责从授权知识库获取原文证据。
- **Supervisor** 负责判断意图、选择并校验任务计划。
- **LangGraph** 负责共享状态、并行执行和任务汇合。
- **MCP** 为智能体提供访问企业业务工具的接口。
- **Java** 负责权限控制、业务核算和最终结果验证。

学习在线协作机制时，建议在 [workflow.py](ai/api/workflow.py) 中沿着 `State → PLANS → validate() → run_graph() → graph.add_edge()` 阅读，再结合第八节的试算案例，追踪每一步输入、输出和证据来源。
