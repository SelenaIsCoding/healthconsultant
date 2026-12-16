# 小脉 · AI 健康咨询师

小脉是一款面向中文用户的健康咨询应用。你可以通过多轮对话整理就诊问题、阅读体检报告、查找健康资料，也可以在确认后保存个人档案和健康计划。

[界面预览](#界面预览) · [快速开始](#快速开始) · [开发指南](docs/development.md) · [设计与评测](docs/README.md)

> [!WARNING]
> 本项目仅用于技术演示与学习，不能替代医生诊断、处方或急救服务。如遇紧急情况，请立即联系当地急救机构或前往急诊。

## 界面预览

**咨询首页**提供健康问答、报告解读、深度搜索和药盒识别四个入口。左侧可以查看历史对话、健康计划和个人档案。

![小脉咨询首页，展示四个咨询入口、会话导航和附件上传区](docs/screenshots/welcome.png)

**对话示例**展示了如何在复诊前把一周的睡眠情况整理成记录模板。

![用户询问如何记录睡眠，小脉给出记录字段和填写示例](docs/screenshots/conversation.png)

截图来自本项目的 Vue 客户端。账号、会话和回答均为模拟数据，仅展示界面交互。

## 快速开始

在仓库根目录使用 Docker 和 Docker Compose。首次运行时创建配置文件，已有 `.env` 可跳过复制。

```bash
cp -n .env.example .env
mkdir -p knowledge
```

编辑 [配置模板](.env.example) 的本地副本 `.env`，按下表填写。

| 用途 | 配置 |
| --- | --- |
| 数据库 | 将 `POSTGRES_PASSWORD` 换成独立的强密码。Compose 会自动配置数据库连接。 |
| 模型服务 | 填写 `OPENAI_API_BASE`、`OPENAI_API_MODEL`、`OPENAI_API_KEY` 和 `ZHIPUAI_API_KEY`。 |
| 文件上传 | Compose 未内置 MinIO。使用上传功能前，设置容器可访问的 `MINIO_ENDPOINT`、访问凭据、存储桶和 `MINIO_SECURE`。 |
| 联网检索 | 按需配置 `TAVILY_API_KEY`。无需联网补充搜索时设置 `WEB_SEARCH_ENABLED=false`。 |

```bash
docker compose up -d --build
docker compose ps -a
curl -fsS http://localhost:8080/api/health
```

迁移服务 `migrate` 成功退出后，等待后端健康检查通过。打开 [小脉](http://localhost:8080)，注册演示账号，试着提问「我想记录一周的睡眠情况，复诊时怎么整理给医生看？」

如需使用本地知识库，把有权使用且允许发送给嵌入服务的资料放进 `knowledge/approved/`，再手动导入。

```bash
docker compose exec backend python -m backend.rag.ingest knowledge/approved
```

> 咨询内容、附件或知识库片段可能发送给外部服务，调用可能产生费用。演示时请使用虚构数据，避免上传真实病历或身份信息。

## 工作原理

Vue 3 客户端通过 Nginx 访问 FastAPI。LangGraph 编排咨询流程，PostgreSQL 保存业务数据和知识索引，MinIO 保存上传文件。

| 环节 | 处理方式 | 相关文档 |
| --- | --- | --- |
| 风险判断 | 检查输入风险，规划咨询任务，并在输出前审核回答 | [咨询工作流](docs/agent_harness_design.md) |
| 技能执行 | 根据任务选择报告解析、药品核验或心理支持等技能 | [技能与工具](docs/agent_skills_design.md) |
| 资料检索 | 融合 pgvector 向量检索和 PostgreSQL 全文检索结果，保留来源信息 | [检索设计](docs/rag.md) |
| 信息保存 | 按轮授权附件，确认后保存档案与计划 | [隐私设计](docs/privacy_design.md) |

## 开发与贡献

[本地开发](docs/development.md#本地开发) · [API](docs/development.md#api) · [测试](docs/development.md#测试) · [常见问题](docs/development.md#常见问题)

提交改动前请阅读 [贡献约定](AGENTS.md)，为行为变更加上回归测试。请勿提交密钥、私人附件、日志、数据库或模型文件。

## 许可证

本项目采用 [MIT 许可证](LICENSE)。第三方模型、数据集和知识库资料分别遵循各自的许可条款。
