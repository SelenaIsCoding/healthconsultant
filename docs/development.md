# 小脉开发指南

[返回首页](../README.md) · [文档导航](README.md)

## 架构

```text
Browser :8080
    │
    ▼
Nginx + Vue 静态文件
    │ 同源 /api（Docker 内网反向代理）
    ▼
FastAPI :8787
    │
    ├── LangGraph
    │     ├── risk routing
    │     ├── task planning
    │     ├── skills
    │     └── answer generation
    │
    ├── PostgreSQL business tables
    │     └── users / sessions / conversations / messages / memories
    │
    ├── MinIO
    │     └── private user uploads
    │
    └── PostgreSQL + pgvector
          ├── knowledge bases / documents / chunks
          ├── vector search
          ├── full text search
          ├── hybrid fusion
          └── retrieval logs
```

一次知识检索的大致流程：

```text
User query
    ├── Query expansion
    ├── pgvector Top K
    └── PostgreSQL FTS Top K
             │
             ▼
     Weighted Hybrid Search
       vector 0.7 + keyword 0.3
             │
             ▼
       Optional Reranker
             │
             ▼
     Context + source metadata
             │
             ▼
            LLM
```

## 项目结构

```text
healthconsultant/
├── backend/                 # 单一 Python 后端包
│   ├── app.py               # FastAPI 应用入口
│   ├── api/                 # API 路由与文件服务
│   ├── agents/              # 意图、风险、回答和搜索 Agent
│   ├── attachments/         # 附件状态、OCR 与清理
│   ├── health/              # 健康档案、报告指标与授权
│   ├── knowledge/           # 知识源、版本、Wiki 编译和检索
│   ├── long_memory/         # 跨会话记忆
│   ├── migrations/          # PostgreSQL 版本迁移
│   ├── core/                # 日志等共享基础设施
│   ├── db_utils/            # PostgreSQL 业务数据访问
│   ├── rag/
│   │   ├── database.py      # SQLAlchemy 模型和 pgvector 建表
│   │   ├── preprocess.py    # 文档解析、切块和入库
│   │   ├── store.py         # pgvector 与全文检索实现
│   │   ├── utils.py         # 查询改写、融合、重排和 Pipeline
│   │   └── model.py         # LLM 与 Embedding Provider
│   ├── skill_runtime/       # 技能包发现、选择、权限和运行状态
│   ├── skills/              # Python 工具实现、注册、执行与 DAG 调度
│   ├── storage/             # MinIO 与本地附件存储
│   ├── workflow/            # LangGraph 状态、节点与编排
│   └── schemas.py           # 共享请求、响应与工作流模型
├── frontend/                # Vue 3、Vite、开发网关与生产 Nginx
├── skills/                  # 声明式技能包与 index.json
├── scripts/                 # 评测、验证与数据处理脚本
├── eval/                    # 评测样例与结果
├── post_train/              # 模型后训练实验
├── knowledge/               # 本地知识源文件（Git 忽略）
├── test/                    # pytest 测试与外部 Provider 示例
├── .env.example             # 配置模板
├── docs/                    # 设计与开发文档
├── requirements.txt
└── compose.yaml
```

[文档导航](README.md) · [领域术语](agents/domain.md)

### 修改技能时从哪里开始

| 需求 | 入口 |
|---|---|
| 修改某项技能的工作说明、依赖和允许使用的工具 | [skills/](../skills/) 下对应的 SKILL.md 和资源文件 |
| 修改自动选择、权限、计划、暂停或恢复 | [backend/skill_runtime/](../backend/skill_runtime/) |
| 修改药盒识别、报告解析、联网检索或 DAG 执行 | [backend/skills/](../backend/skills/) |
| 修改咨询分支、必需动作和完成条件 | [backend/workflow/](../backend/workflow/) |

例如，药品咨询的[技能包](../skills/medication-guidance/SKILL.md)描述任务，[运行时](../backend/skill_runtime/selector.py)负责选择技能包，[工作流](../backend/workflow/action_runtime.py)调用[药品核验工具](../backend/skills/medicine_reader.py)。关闭技能包功能后，基础工作流仍可调用 Python 工具。修改技能包后运行 `python -m backend.skill_runtime.validate` 校验目录。

运行时数据库、上传文件、日志、模型、训练结果和前端构建产物不应作为源码提交。

## 环境要求

- Python 3.10 或 3.11
- Node.js 18+
- npm 9+
- PostgreSQL 15+，并安装 pgvector 扩展
- MinIO 或其他 S3 兼容对象存储
- 可用的智谱 AI 和 OpenAI 兼容模型服务
- Docker + Docker Compose（推荐部署方式）

当前默认模型配置：

- 智谱 `glm-4-flash`：部分 Agent
- OpenAI 兼容 Chat API：最终回答及查询改写
- SiliconFlow `BAAI/bge-m3`：Embedding，输出维度为 1024

## 快速开始

### Docker Compose 部署（推荐）

Compose 启动 PostgreSQL、运行一次数据库迁移，再启动 FastAPI 和 Nginx。上传功能需要另行配置容器可访问的 MinIO。

```bash
cp .env.example .env
# 按首页说明配置模型服务和 POSTGRES_PASSWORD
mkdir -p knowledge
docker compose up -d --build
```

启动后访问 `http://localhost:8080`。如需更换宿主机端口，在 `.env` 设置 `APP_PORT`。查看状态和日志：

```bash
docker compose ps
docker compose logs -f backend
```

业务数据和 RAG 数据均保存在 PostgreSQL，原始上传文件保存在 MinIO。

Nginx 将同源的 `/api/` 请求转发给后端。

## 本地开发

### 1. 安装 Python 依赖

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Windows 激活命令：

```powershell
.venv\Scripts\activate
```

RAG 的关键 Python 依赖是：

```text
SQLAlchemy
pgvector
psycopg[binary]
```

完整依赖包含 OCR 和模型相关组件，首次安装可能耗时较长。

### 2. 安装前端依赖

```bash
cd frontend
npm install
cd ..
```

### 3. 启动 PostgreSQL + pgvector

推荐直接运行带 pgvector 扩展的镜像：

```bash
docker run -d \
  --name healthconsultant-postgres \
  -e POSTGRES_DB=healthconsultant \
  -e POSTGRES_USER=postgres \
  -e POSTGRES_PASSWORD=postgres \
  -p 127.0.0.1:5432:5432 \
  -v healthconsultant_pgdata:/var/lib/postgresql/data \
  pgvector/pgvector:pg17
```

确认数据库可用：

```bash
docker exec healthconsultant-postgres \
  psql -U postgres -d healthconsultant \
  -c "CREATE EXTENSION IF NOT EXISTS vector;"
```

应用启动 RAG 时也会尝试创建 `vector` 扩展和相关表，因此数据库账号至少需要建表权限；如果没有扩展创建权限，请让数据库管理员提前执行上述 SQL。

### 4. 配置环境变量

```bash
cp .env.example .env
```

最小配置示例：

```dotenv
# Chat / Agent providers
OPENAI_API_KEY=your_openai_compatible_key
OPENAI_API_BASE=https://api.siliconflow.cn/v1
OPENAI_API_MODEL=Qwen/Qwen2.5-7B-Instruct
ZHIPUAI_API_KEY=your_zhipuai_key

# RAG database
RAG_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/healthconsultant
RAG_KNOWLEDGE_BASE_ID=medical-default
RAG_EMBEDDING_DIMENSION=1024

# Business data
APP_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/healthconsultant
```

不要提交 `.env` 或任何 API Key。

主要变量：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `RAG_DATABASE_URL` | 无 | PostgreSQL SQLAlchemy URL，必填 |
| `RAG_KNOWLEDGE_BASE_ID` | `medical-default` | 默认知识库 ID |
| `RAG_EMBEDDING_DIMENSION` | `1024` | `chunks.embedding` 维度 |
| `APP_DATABASE_URL` | 复用 `RAG_DATABASE_URL` | 用户、会话等业务数据的 PostgreSQL URL |
| `MEDICAL_GRAPH_LOG_LEVEL` | `INFO` | 应用日志级别 |
| `MINIO_ENDPOINT` | `localhost:9000` | MinIO API 地址，可带 `http://` 或 `https://` |
| `MINIO_ACCESS_KEY` | 无 | MinIO Access Key，必填 |
| `MINIO_SECRET_KEY` | 无 | MinIO Secret Key，必填 |
| `MINIO_BUCKET` | `healthconsultant-files` | 私有文件 Bucket |
| `MINIO_SECURE` | 根据 Endpoint | 是否使用 TLS |
| `VUE_API_PORT` | `8787` | FastAPI 端口 |
| `CORS_ALLOWED_ORIGINS` | `http://localhost:5173` | 逗号分隔的浏览器跨域来源；Docker 同源访问不依赖 CORS |
| `APP_PORT` | `8080` | Docker 部署对外 Web 端口 |
| `POSTGRES_PASSWORD` | 无 | Docker PostgreSQL 密码，部署前必须修改 |
| `NODE_PORT` | `3000` | 仅本地开发使用的 Express 网关端口 |
| `PYTHON_API_BASE` | `http://localhost:8787` | 仅本地开发使用的 Express 转发目标 |
| `VITE_API_BASE` | 空 | 浏览器 API 基地址；空值走 Vite 代理 |
| `TAVILY_API_KEY` | 空 | 可选网页搜索密钥 |

`RAG_EMBEDDING_DIMENSION` 必须与 Embedding Provider 输出完全一致。修改维度后需要重建 `chunks` 表或执行数据库迁移，不能只修改 `.env`。

### 5. 初始化数据库与准备知识库

首次启动前，在仓库根目录执行 `python -m backend.migrations upgrade`。如不使用本地知识库，可直接进入第 6 步。

将医学资料放入仓库根目录的 `knowledge/`：

```text
knowledge/
└── approved/
    ├── guideline.txt
    └── clinical_reference.docx
```

当前预处理器支持：

- `.txt`：递归读取文本文件
- `.docx`：读取正文段落，并把表格按“表头：单元格值”转换为文本
- `.pdf`：按页提取文本。扫描件需先做 OCR 并核对识别结果。

将已核对、可发送给 Embedding 服务的资料放入独立子目录。应用不会在首次咨询时自动导入。以下示例从仓库根目录执行，导入时会调用外部 Embedding API。

```bash
python -m backend.rag.ingest knowledge/approved
```

默认按 700 字符切块，相邻片段重叠 80 字符。重复运行会跳过已完成的文档。若文件内容已变更，对需要更新的目录追加 `--force` 重新入库。

### 6. 启动应用

本地开发时，一条命令启动 FastAPI、Express 和 Vue：

```bash
cd frontend
npm run dev
```

访问地址：

- Web：<http://localhost:5173>
- Express：<http://localhost:3000>
- FastAPI：<http://localhost:8787>
- Swagger：<http://localhost:8787/docs>
- 健康检查：<http://localhost:8787/api/health>

也可以分别启动：

```bash
# Terminal 1：仓库根目录
python -m uvicorn backend.app:app --host 0.0.0.0 --port 8787 --reload

# Terminal 2
cd frontend && npm run node

# Terminal 3
cd frontend && npm run client
```

健康检查会验证 FastAPI 及业务 PostgreSQL 初始化；RAG 表会在首次初始化 RAG Pipeline 时建立。

## RAG 数据模型

RAG 初始化会创建以下 PostgreSQL 表：

| 表 | 用途 |
| --- | --- |
| `knowledge_bases` | 知识库及 Embedding 模型信息 |
| `documents` | 原始文件、解析状态与 chunk 数量 |
| `chunks` | 内容、JSONB metadata 和 vector embedding |
| `retrieval_logs` | 查询、命中结果、分数与耗时 |
| `conversations` | RAG 会话扩展模型 |
| `messages` | 可保存回答和 source chunks 的扩展模型 |

`chunks` 会创建 PostgreSQL FTS GIN 索引。向量查询使用 pgvector cosine distance；后续数据量增大时可增加 HNSW 索引。

检索结果统一包含：

```json
{
  "chunk_id": "chunk::...",
  "document_id": "document::...",
  "content": "...",
  "vector_score": 0.82,
  "keyword_score": 0.65,
  "fusion_score": 0.77,
  "rerank_score": null,
  "metadata": {
    "title": "clinical_reference.docx",
    "source": "knowledge/clinical_reference.docx",
    "page": 12
  }
}
```

## API

认证接口：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/health` | API 健康检查 |
| `POST` | `/api/auth/register` | 注册并返回访问令牌 |
| `POST` | `/api/auth/login` | 登录并返回访问令牌 |
| `POST` | `/api/auth/logout` | 注销当前令牌 |

登录后的业务接口使用：

```http
Authorization: Bearer ACCESS_TOKEN
```

主要资源接口：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET/POST` | `/api/conversations` | 查询或创建会话 |
| `PUT/DELETE` | `/api/conversations/{conversation_id}` | 修改或删除会话 |
| `GET/POST` | `/api/conversations/{conversation_id}/messages` | 查询消息或发送咨询 |
| `GET/POST` | `/api/files` | 查询或上传附件 |
| `GET/DELETE` | `/api/files/{file_id}` | 查询或删除附件 |
| `GET/POST` | `/api/memories` | 查询或创建长期记忆 |
| `DELETE` | `/api/memories/{memory_id}` | 停用长期记忆 |

以注册和发送消息为例：

```bash
curl -X POST http://localhost:8787/api/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"username":"demo","password":"password123"}'
```

从响应中取得 `access_token` 和 `conversation_id`，然后发送消息：

```bash
curl -X POST \
  http://localhost:8787/api/conversations/CONVERSATION_ID/messages \
  -H 'Authorization: Bearer ACCESS_TOKEN' \
  -H 'Content-Type: application/json' \
  -d '{"content":"最近两天咳嗽并伴有低烧，应该注意什么？"}'
```

以 `/docs` 中生成的 OpenAPI 文档为最终接口依据。

## 测试

运行完整测试：

```bash
python -m pytest test
```

运行核心离线测试：

```bash
python -m pytest test/api test/agents test/skills test/rag/test_hybrid_search.py
```

运行 Hybrid Search 测试：

```bash
python -m pytest test/rag/test_hybrid_search.py
```

数据库集成和真实模型评测需要有效 API Key、PostgreSQL/pgvector 连接及准备好的知识数据。

代码质量检查：

```bash
pre-commit run --all-files
```

前端构建：

```bash
cd frontend
npm run build
```

## 数据与安全

- 用户、会话和消息：`APP_DATABASE_URL` 指向的 PostgreSQL，未配置时复用 `RAG_DATABASE_URL`
- 原始上传文件：MinIO 私有 Bucket，数据库只保存 `minio://bucket/object` 引用
- RAG chunk 和 Embedding：由 `RAG_DATABASE_URL` 指向的 PostgreSQL + pgvector
- 私有附件：默认 `.private/files/`
- 日志：`logs/`
- 浏览器认证信息：浏览器本地存储

安全要求：

- 不要提交 `.env`、API Key、数据库密码或访问令牌。
- 不要把真实患者数据加入测试、知识库或日志。
- 生产环境必须限制 CORS、使用 HTTPS、采用独立数据库账号并设置最小权限。
- PostgreSQL 不应使用示例密码，也不应直接暴露到公网。
- 上传文件和 retrieval log 可能含敏感信息，应配置保留周期、访问控制和备份策略。

## 常见问题

### `RAG_DATABASE_URL or DATABASE_URL must be configured`

确认仓库根目录存在 `.env`，且包含：

```dotenv
RAG_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/healthconsultant
```

### `extension "vector" is not available`

当前 PostgreSQL 未安装 pgvector。使用 `pgvector/pgvector` Docker 镜像，或为现有 PostgreSQL 安装对应版本的 pgvector 系统包。

### `permission denied to create extension vector`

让管理员在目标数据库执行：

```sql
CREATE EXTENSION IF NOT EXISTS vector;
```

之后应用账号只需要访问 Schema、建表和读写数据的权限。

### `expected N dimensions, not 1024`

Embedding 模型输出维度与 `RAG_EMBEDDING_DIMENSION` 或已有 `chunks.embedding` 类型不一致。确认模型维度，并通过数据库迁移或重建 RAG 表修正。

### 首次咨询很慢

首次 RAG 初始化需要读取知识文件、切块、远程生成 Embedding 并写入 PostgreSQL。文档较多时耗时明显；观察应用日志和 `retrieval_logs` 判断具体阶段。

### 修改知识文件后没有更新

自动入库只在知识库为空时执行。已有数据不会仅因本地文件变化而自动覆盖，需要执行显式重建。

### `/api/health` 正常但咨询失败

健康检查目前不验证 RAG 数据库或模型 API。继续检查 PostgreSQL、`RAG_DATABASE_URL`、`OPENAI_API_KEY`、`OPENAI_API_BASE`、`OPENAI_API_MODEL` 和 `ZHIPUAI_API_KEY`。

### 页面无法连接 API

Docker 部署先访问 <http://localhost:8080/healthz>，再运行 `docker compose ps` 和 `docker compose logs backend frontend`。本地开发则访问 <http://localhost:8787/api/health>，并确认 Express 使用的 `PYTHON_API_BASE` 指向正确地址。

## 开发约定

贡献前阅读 [AGENTS.md](../AGENTS.md)。Python 代码使用四空格和 Black 风格，测试使用 pytest。涉及路由、风险分级、状态迁移、文档切分或检索排序的修改应添加回归测试。

建议提交前执行：

```bash
python -m pytest test
pre-commit run --all-files
cd frontend && npm run build
```

更完整的 RAG 设计目标与演进顺序参见 [rag.md](rag.md)。

### 联网补充检索

默认启用 `WEB_SEARCH_ENABLED=true`，使用 `TAVILY_API_KEY` 检索官方医疗来源。
本地知识库与网络检索并行执行，网页作为补充证据；发生冲突时，回答按本地知识库处理并说明差异。
网络超时或未配置 Key 不阻断本地回答。执行步骤会显示两种检索状态，回答下方提供来源链接。
将 `WEB_SEARCH_ENABLED=false` 可关闭联网检索。仅发送当前问题，不发送附件、会话历史或长期记忆。
