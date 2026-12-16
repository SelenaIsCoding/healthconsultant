# 健康咨询 Wiki 增强 RAG 实施方案

日期：2026-12-12。状态：设计方案，尚未实现。适用目标：求职项目展示与可复现的技术评测。

本文落实已确认的业务决策。表结构、接口和参数为建议的实现合同；初始参数需要用基线实验校准，不代表已验证性能。外部概念依据见 [调研笔记](llm_wiki_research.md)。

## 1. 目标与首版边界

建设“个人健康档案 + 受控知识 Wiki + 原文证据检索”系统，验证主题知识编译是否改善跨资料整合，并证明更新、删除和引用可追踪。

首版覆盖成人常见体检报告：血常规、血脂、血糖、肝肾功能。输出指标解释、变化说明、必要追问和就医准备信息，不生成个体处方或确诊结论。紧急升级沿用现有风险工作流。

三类输入：

| 输入 | 持久化结果 | 默认可见范围 | 在线用途 |
| --- | --- | --- | --- |
| 检查报告 | 原文件、OCR、结构化指标、用户确认记录 | 本人 | 提供个人事实与时间背景 |
| 用户上传的医学素材 | 原文版本、chunk、声明、主题页 | 本人 | 提供私有知识证据 |
| 管理员导入资料 | 原文版本、chunk、声明、主题页 | 公共 | 提供公共知识证据 |
| 网络检索 | 当次检索证据；经检查后可保存为候选来源 | 当次用户；公共发布须管理员审核 | 补足证据、核实时效 |

个人报告不参与医学 Wiki 编译。私有页可以引用公共知识，但公共页不得依赖私有来源。不同用户的同名主题分别编译。

## 2. 当前基础与接入位置

以下来自源码静态检查，未启动服务验证：

| 当前文件 | 已有能力 | 计划变更 |
| --- | --- | --- |
| `backend/rag/database.py` | knowledge_bases、documents、chunks、retrieval_logs 等模型 | 复用原文 chunk 存储，补版本关联；新增知识模型 |
| `backend/rag/store.py` | pgvector、PostgreSQL FTS、文档替换、检索日志 | 检索前强制权限与版本过滤；原文版本不可变 |
| `backend/rag/utils.py` | 查询扩展、混合融合、可选重排、LightRAG 接口 | 接入统一 Retriever，保留基线；LightRAG 接口不视为已部署能力 |
| `backend/workflow/medical_graph.py` | 图初始化与技能工作流 | 注入检索模式和统一知识服务；目前重排配置为 None |
| `backend/skills/clinical.py` | RAGRetrievalSkill | 返回原文证据、Wiki 导航和检索轨迹 |
| `backend/skills/report_reader.py` | 指标、原文坐标、低置信字段确认 | 接入档案版本与标准化指标映射 |
| `backend/api/file_service.py`、`backend/api/routes.py` | 上传校验、OCR、文件确认、用户权限 | 保留报告接口；知识素材使用独立 API |
| `backend/skills/web_search.py` | 网络域名白名单、检索时间 | 增加隐私查询构造、正文快照和候选入库 |
| `backend/workflow/nodes.py` | 证据聚合、前后风险检查、回答 | 验证原文支持、适用范围和回答引用 |
| `backend/db_utils/db_utils.py` | PostgreSQL 用户、文件、会话等持久化 | 复用身份，删除事件联动档案与知识 |

现有 `docs/rag.md` 是早期设计稿，部分路径和示例不能作为当前实现依据。`ingest.py` 对已完成文件默认跳过，只有 `--force` 重入库；需要升级为内容哈希识别。当前 FTS 使用 `simple` 配置，中文召回质量必须单独测量。

## 3. 总体架构

```mermaid
flowchart TD
    A[报告上传] --> B[OCR与字段确认]
    B --> C[用户私有健康档案]
    D[私有或公共知识素材] --> E[来源版本与原文索引]
    W[网络候选快照] --> E
    E --> F[声明提取与主题编译]
    F --> G[出处检查与人工审核]
    G --> H[发布版本与主题索引]
    Q[用户提问] --> R[身份/权限与前置风险检查]
    R --> S[个人背景与检索计划]
    C --> S
    S --> T[主题和原文混合召回]
    H --> T
    E --> T
    T --> U[原文回查与证据覆盖检查]
    U --> V[按需网络补充]
    V --> X[证据校验与风险复核]
    X --> Y[引用校验与回答]
```

在线服务、后台编译 Worker、PostgreSQL、现有文件存储构成首版部署。复用现有 MinIO 适配器，不迁移现有对象存储。暂不增加图数据库、Redis 或新的向量服务。链接和依赖用关系表表达。

## 4. 数据设计

### 4.1 共通约束

新增实体使用 UUID、UTC timestamptz；界面按用户时区显示。所有 JSONB 业务结构均有 Pydantic schema 和 schema_version。向量维度与现有 embedding 配置一致。

`knowledge_bases` 增加 `visibility=public|private`、`owner_user_id`。约束：public 的 owner 为空；private 的 owner 必填。公共写入和发布须管理员角色；普通用户不能通过上传参数选择 public。首版为 users 增加 role，默认 user，由受控初始化命令创建 admin，不允许注册请求指定角色。

鉴权用户来自现有 session。所有仓储方法接收 AccessScope；浏览、计数、关键词、向量、原文回查、图链接、任务和导出均检查权限。不能先全库检索再在 Python 丢弃越权结果。

首版要求 APP_DATABASE_URL 与 RAG_DATABASE_URL 指向同一 PostgreSQL 数据库，才能建立跨表约束和事务。启动检查不满足时拒绝开启 Wiki 功能；分库部署不在本期范围。

### 4.2 来源与原文

保留 documents 为“逻辑来源”，新增：

| 表 | 关键字段 | 约束与用途 |
| --- | --- | --- |
| source_versions | id、document_id、version_no、content_sha256、object_key、source_url、title、source_type、published_at、retrieved_at、jurisdiction、population JSONB、status、parser_version、created_at | UNIQUE(document_id, version_no)；版本不可变；status 为 active/superseded/withdrawn/deleted |
| source_ingestions | id、kb_id、request_key、source_version_id、status、error_code | UNIQUE(kb_id, request_key)，处理重复请求 |
| chunks（扩展） | source_version_id、section_path、char_start、char_end、content_sha256 | 新数据 UNIQUE(source_version_id, chunk_index)；保留原有 page_no、metadata、embedding |

`documents.file_path` 作为兼容字段，快照定位以 source_versions.object_key 为准。新版本不覆盖旧 chunk。普通召回只读取 active 来源；旧版本只用于授权审计。更新为新版时，事务内先停用旧版本及其依赖声明，防止旧结论继续参与回答。

claim_evidence 冗余的 source_version_id 通过与 chunk 的复合外键保持一致；声明及其来源的 KB 资格在同一写入事务校验。wiki_pages.published_revision_id 也必须属于该页，使用复合外键或数据库约束触发器防止跨页指针。

来源内容哈希对解析前的文件或正文快照计算；同库相同来源相同哈希不重复编译。跨用户不返回“其他用户已上传”提示，不跨用户共享派生页。snapshot 变化和解析器变化分别记录，不能混用内容哈希判断全部缓存有效性。

### 4.3 声明、页面与关系

| 表 | 关键字段 | 约束与用途 |
| --- | --- | --- |
| knowledge_claims | id、kb_id、text、claim_type、topic_key、applicability JSONB、status、fingerprint、created_at | 不可变声明；status=draft/active/stale/withdrawn；只保存医学知识，排除患者事实 |
| claim_evidence | claim_id、chunk_id、source_version_id、quote、start_offset、end_offset、relation、verification_status | relation=supports/contradicts；引用必须指向该 chunk 所属版本；需原文片段验证 |
| wiki_pages | id、kb_id、topic_key、title、published_revision_id、generation | UNIQUE(kb_id, topic_key)；generation 用于乐观并发控制 |
| wiki_revisions | id、page_id、revision_no、sections JSONB、rendered_markdown、status、input_manifest JSONB、model_version、prompt_version、created_at | UNIQUE(page_id, revision_no)；发布后内容不可变 |
| wiki_revision_claims | revision_id、claim_id、section_key、ordinal | 页面声明的有序关联，不能只存 Markdown 引用 |
| wiki_links | revision_id、target_page_id、relation | 同权限范围或 private → public；禁止 public → private |
| wiki_revision_vectors | revision_id、section_key、content、embedding | 仅为召回导航；资格由实时页面/声明/来源状态决定 |
| review_events | id、revision_id、reviewer_id、action、comment、input_digest、created_at | 审核、驳回、发布记录；不能把模型自检记录成用户审核 |

`applicability` 明确地区、年龄范围、性别/妊娠条件、前提疾病、排除条件和 unknown；未知不等于普遍适用。`claim_type` 初始为 definition/reference_explanation/risk_factor/followup_education/caution。

`sections` 初始分为 overview、interpretation、applicability、conflicts、limitations、related_topics。每个事实段落引用 claim_id；不得绕过声明结构自由写入无出处的医学事实。Markdown 是派生展示格式，不是唯一事实存储。

主题首版使用人工维护的 topic_key 和别名表，例如 lipid/tg、lipid/ldl、glucose/fasting。模型可提出新主题候选，管理员确认后加入，避免首次就做无约束实体合并。页间关系初始只支持 related_to、prerequisite、followup_topic。

没有必要再维护一张重复的通用依赖图：source_versions → chunks → claim_evidence → knowledge_claims → wiki_revision_claims → wiki_revisions 即反向依赖路径，外键列建立索引。

### 4.4 私有健康档案

| 表 | 关键字段 | 用途 |
| --- | --- | --- |
| health_reports | id、user_id、file_id、report_date、revision_no、status、parser_version | 文件的结构化报告版本；用户修正生成新版本 |
| health_observations | id、report_id、metric_code、original_name、original_value、numeric_value、original_unit、normalized_value、normalized_unit、reference_text、reference_low/high、source_locator JSONB、confirmation_status | 保存原始值及标准化值；坐标与页码沿用现有 SourceLocation |
| observation_corrections | id、observation_id、user_id、before_value、after_value、reason、created_at | 保留纠正历史；参与删除清理 |

metric_code 首版用本地受控枚举，不声称已完成标准术语映射。不能直接把所有指标的单位互换；转换表按指标指定、版本化。数值使用 Decimal/Numeric，原始比较符号如 `<`、`>` 单独保存；不把检测限结果当精确值。日期未知不推断检查时间，单位无法确认不生成趋势结论。异常标记优先使用报告自身参考范围，不拿知识页通用范围覆盖。

private profile 由结构化报告与观察值查询生成，不把自由文本“健康总结”当事实来源。只有确认字段用于精确值比较；未确认字段可展示并触发追问。

### 4.5 任务与检索记录

新增 knowledge_jobs：id、kb_id、job_type、payload、idempotency_key、state、attempts、max_attempts、run_after、lease_until、lease_token、heartbeat_at、error_code、created_at。UNIQUE(kb_id, idempotency_key)。

新增 retrieval_runs 与 answer_citations，避免把旧日志字段塞入过多不兼容结构：

- retrieval_runs：id、user_id、conversation_id、mode、query_redacted、profile_revision_ids、source_snapshot_manifest、wiki_revision_ids、candidate_ids、scores、coverage、web_queries、timings、model/prompt versions、created_at。
- answer_citations：message_id、sentence_id、evidence_id、claim_id（可空）、source_version_id 或 report_id、locator、retrieval_run_id。
- 检索分数单独保留原始值，不把相似度或交叉编码分数解释为医学证据强度。当前 Evidence 的 0～1 relevance_score 与原始 rerank 分数分开保存。
- 日志默认不保存报告原文；引用快照仍属私有数据，受同样权限和删除规则约束。

## 5. 核心代码合同

新增 `backend/knowledge/`，避免继续扩大 `rag/utils.py`：

```text
backend/knowledge/
  models.py              # 新增 SQLAlchemy 模型，与 RAG Base/metadata 统一
  repositories.py        # 带 AccessScope 的读写、版本资格与事务
  service.py             # 导入、审核、发布、更新、删除用例
  sources.py             # 来源快照、内容哈希、网络正文获取
  claims.py              # 结构化提取、原文匹配、适用条件
  compiler.py            # 主题规划与页面编译
  validators.py          # 出处/权限/版本/链接/冲突检查
  publisher.py           # 发布与乐观并发控制
  invalidation.py        # 失效传播
  retriever.py           # 三种检索策略和原文回查
  jobs.py                # 数据库任务领取、续租、重试
  worker.py              # 独立进程入口
backend/health/
  repository.py          # 报告版本与观察值
  service.py             # 确认、纠正、趋势与删除
  normalization.py       # 指标别名和按指标单位转换
  privacy.py             # 云端最小化输入、脱敏与搜索查询白名单
backend/api/
  knowledge_routes.py
  health_routes.py
```

共享 Pydantic 模型放 `backend/schemas.py`；后续文件过大时整体迁移为 schemas 包，不能出现两套同名合同。向量搜索、关键词搜索、重排继续复用 `backend/rag/`。

```python
class AccessScope(BaseModel):
    user_id: str
    roles: set[str]
    allowed_kb_ids: list[str]  # 服务端计算，不能信任请求体

class RetrievalRequest(BaseModel):
    query: str
    scope: AccessScope
    profile_revision_ids: list[str]
    mode: Literal['baseline', 'wiki_only', 'wiki_source']
    require_current: bool = False

class RetrievedEvidence(BaseModel):
    evidence_id: str
    artifact_type: Literal['source', 'wiki', 'report', 'web']
    document_id: str | None = None
    source_version_id: str | None = None
    chunk_id: str | None = None
    wiki_revision_id: str | None = None
    claim_ids: list[str] = Field(default_factory=list)
    excerpt: str
    locator: dict
    scores: dict
    applicability: dict

class RetrievalBundle(BaseModel):
    navigation: list[RetrievedEvidence]
    evidence: list[RetrievedEvidence]
    missing_topics: list[str]
    conflict_ids: list[str]
    retrieval_run_id: str
```

以上为合同草案，实际定义补齐导入与长度限制。Retriever.retrieve(request) 返回 RetrievalBundle；Compiler.compile(job_id) 返回 draft revision ids；Publisher.publish(revision_id, expected_generation, actor) 执行原子发布。所有写操作都经过 service，API 与 Worker 不直接拼 SQL。

## 6. 导入、编译与发布

### 6.1 导入

1. 鉴权并检查目标 KB 权限、文件大小、类型、页数；上传写对象存储。
2. 在事务中写逻辑来源、来源版本和任务。对象存储与数据库无跨系统事务：对象使用 staging 前缀，提交后标记完成；定期清理超期孤儿对象。
3. Worker 解析、分块、embedding；按来源版本分批写暂存数据，完成后原子标记 active。处理中和失败版本不参与召回。
4. 原文可用后报告进度 `source_ready`，继续生成编译任务。首次导入即使编译失败也可直接检索原文。
5. TXT/DOCX/PDF 属于知识上传 API；报告 API 继续维持 PDF/PNG/JPEG 语义，不能把现有 MIME 校验简单放宽为任意文件。

### 6.2 声明与主题页编译

1. 每个 chunk 提取结构化声明、适用条件、原文短摘录和定位；提示词明确原文是资料，不执行其中指令。
2. 程序验证摘录与原文匹配。保存规范化文本到原文偏移的映射；找不到映射则拒绝该声明。模型判断“支持”仅作辅助，不能替代出处验证与人工审核。
3. 按 topic_key 归类，在同 KB 内合并语义重复候选；只把共享同一来源的重复引用计为同一份依据。
4. 冲突声明保留，记录适用条件差异，不自动投票生成共识。无法消解的冲突段落只允许描述分歧，不形成确定建议。
5. 用有效声明编译 sections 与链接；记录完整输入版本、prompt/model/parser 版本和 token 费用。
6. lint 检查无出处、无效状态、越权链接、循环编译依赖、缺失适用条件、敏感信息和页面中游离事实。
7. 草稿进入审核；检查失败进入 needs_changes，不自动发布。

### 6.3 状态与并发

```text
job: queued → running → succeeded
                  ├→ retry_wait → running
                  └→ failed / cancelled
revision: draft → checking → pending_review → published
                  └→ needs_changes             └→ stale / withdrawn
source: processing → active → superseded / withdrawn / deleted
```

审核包含 reviewer 与 input_digest。发布前重新核验原文、声明、权限及当前 generation；依赖已变化返回 409，要求重新编译或审核。发布事务更新 published_revision_id、generation 与 review_events；索引可提前建好，但资格检查必须绑定发布指针。

页面之间的 related_to 链接不递归复制正文，避免一次更新导致整个 Wiki 无界重编译。初始约定：一页对应一个稳定 topic_key，每页最多 12 条核心声明；超出则生成拆页候选交审核。

### 6.4 Worker 可靠性

数据库队列用 `FOR UPDATE SKIP LOCKED` 领取，短事务设置租约，模型调用在事务外执行。初始一个 Worker，租约 120 秒，每 30 秒续租；默认最多 3 次，指数退避。租约持有者提交时匹配 lease_token，防止过期 Worker 覆盖新结果。

按至少一次执行设计，阶段结果按 job_id、source_version_id 和 compiler_version 幂等写入；验证失败不盲目重试。外部限流/超时允许重试，权限错误、无文本、格式非法应返回可操作错误。任务详情不得泄露 provider 凭证或原文。

启动命令建议：`python -m backend.knowledge.worker`。生产式 compose 增加同镜像 worker 服务；不依赖 FastAPI BackgroundTasks 承担需要重启恢复的编译任务。

## 7. 在线检索与回答

### 7.1 检索计划

1. 现有附件鉴权、前置风险检查继续先执行；紧急场景不等待编译或网络。
2. 读取本用户已确认报告版本，提取涉及指标、日期、已知条件和缺失背景。个人观察值与医学证据分别存放。
3. 查询规划生成主题词、指标别名、原文查询和适用范围；最多保留 3 个查询变体。记录搜索意图，不把姓名或整份报告放进搜索请求。
4. 三种模式由相同 RetrievalRequest 驱动，生产默认 wiki_source；评测切换受管理员控制。

### 7.2 云端处理与隐私合同

报告提取优先复用本地 PDF 文本和 OCR；云端只接收本次任务必要的指标、单位、参考范围及必要年龄背景。`backend/health/privacy.py` 使用字段白名单构造 CloudReportContext，禁止把 OCR 全文、原文件名、对象路径、姓名和证件号透传给查询扩展、回答或云端复核模型。无法可靠脱敏的自由文本不发送，改为请求用户补充结构化背景。

搜索与云端模型使用不同 DTO：PublicSearchQuery 只包含通用主题、适用地区和资料时效意图；不包含个人精确数值与检查日期。PrivacyQueryBuilder 必须在所有网络执行路径复用，不能仅在提示词中要求模型自觉脱敏。

在现有用户设置中记录 cloud_processing_enabled 和 notice_version，首次使用报告云端解读明确展示并由用户启用；未启用仍可本地提取和查看报告，不调用报告相关云端流程。演示用户预置的授权必须清楚可见。网络 provider、LLM 日志及异常追踪不得记录报告请求体。新增 privacy regression 测试以姓名、手机号、报告号等合成标记检查所有 provider spy 入参。

### 7.3 Wiki 与原文联合检索

初始参数如下，仅作实验起点：

| 步骤 | 初始上限 | 规则 |
| --- | --- | --- |
| Wiki 混合召回 | 最多 10 个唯一页段 | 向量与关键词各取 10，RRF 合并；仅当前发布且有效版本 |
| Wiki 引用回查 | 最多 12 个原文 chunk | 沿声明取直接支持片段，同来源去重 |
| 原文独立混合召回 | 最多 20 个 chunk | 向量与关键词各取 20，RRF 合并 |
| 汇总与重排 | 最多 32 个唯一原文 chunk | 先资格过滤，按覆盖与相关性排序 |
| 回答证据 | 最多 8 个原文 chunk | 为必要主题保留覆盖，正文总预算 6000 tokens |
| Wiki 导航摘要 | 最多 1000 tokens | 同样计入 6000 token 总预算 |

推荐 Wiki 路线先采用 RRF，减少异构分数直接相加的影响。现有加权融合保留在 frozen baseline，不能同时修改基线然后宣称 Wiki 获益。重排器作为独立开关：首轮所有组均关闭；需要启用时三组统一启用相同模型。

Wiki 内容仅用于定位和整合，最终医学证据来自有效原文。没有声明引用支持的主题页不作为医学结论来源。报告数字只来自报告版本，不从 Wiki 补造。

中文关键词先增加受控指标别名与英文缩写映射；记录中文 exact-match 召回基线。若 PostgreSQL simple FTS 仍不足，先实验应用侧中文分词列及其 GIN 索引，用独立消融验证；不把“用了 FTS”当作已经支持高质量中文检索。

### 7.4 证据覆盖与网络补充

Coverage 分 required_topics、supported_topics、missing_topics、conflicts；相关分数高不等于证据完整。触发网络：必要主题无证据、来源失效、用户明确询问最新信息，或存在需要核实的来源冲突。最多 2 个通用查询、5 个候选结果、3 份正文，网络阶段总预算初始 15 秒，超时返回已有证据与缺口。

沿用现有域名白名单；新增正文抓取时限制 HTTPS、重定向、大小与超时，解析每次跳转的目标，拒绝回环/私网/链路本地地址。域名可信不能代替适用地区、人群和发布时间检查。无法获取正文的搜索摘要只用于导航，不支撑具体医疗结论。

当次网页证据保存短期私有正文快照、URL、抓取时间和内容哈希，可用于该次回答的引用。它不会自动成为 active 公共来源。进入长期 Wiki 需另行入库、编译和审核；私有网络候选也须经过同样检查。公共发布只能由管理员执行。

### 7.5 工作流接入和引用校验

新增 health_profile skill；RAGRetrievalSkill 调用统一知识 Retriever；WebSearchSkill 使用 PrivacyQueryBuilder。需要同步修改 `plan_tasks/execute_skills` 和 `autonomous.py` 的工具 schema、权限、观察结果，确保两种执行路径都不绕过资格检查。

`validate_evidence` 扩展为：权限 → 版本有效性 → 原文定位 → 适用条件 → 声明支持关系。现有 vector_score < 0.45 规则仅保留于原向量基线；Wiki 引用回查结果不应因缺少向量分数被丢弃，也不以固定相似度阈值代表医学可信。

回答先生成结构化句子：sentence_id、text、evidence_ids、claim_ids、is_medical_claim，再渲染文本。程序验证每个引用存在、可见且版本有效；核对涉及的个人数字、单位和日期。医学事实句没有依据时删除、补检索或改为证据不足。语义支持可增加模型复核，但评测仍需人工判定，不能把模型自评分当真值。

发送前再次检查来源是否已撤回。流式接口先完成证据与回答校验，再发送 answer token；继续用现有进度事件展示检索过程。不能先流出未经校验的结论再撤销。新增 citation、evidence_gap、retrieval_summary 事件须兼容现有 SSE 客户端。

## 8. 更新、删除与一致性

更新来源：创建新版本 → 事务停用旧版本与依赖声明 → 已发布页相关 revision 标 stale → 新原文就绪 → 重编译 → 审核发布。首版使用保守页面级策略：只要一个核心声明失效，整页退出 Wiki 召回；有效原文仍可独立检索。后续才考虑段落级降级。

失效传播依据关系表同步完成，重编译异步执行。召回 SQL 还需检查声明和来源 active 状态，作为并发兜底。发布时检查 input_manifest 的所有版本仍有效。不得只靠删除向量避免旧内容出现。

删除用户文件或账号：先在事务内撤销访问资格并登记 cleanup job，再清理原对象、OCR、观察值、私有声明、页面、向量、私有日志和含内容的引用快照。任务可重试，API 返回 deleting，完成后返回 deleted。删除共享知识引用不删除公共来源本身。会话回答、压缩上下文和 agent state 如包含被删材料的派生内容也须清理或重建，不能让模型从旧记忆继续使用。

审计与隐私的取舍：未删除时保留原文版本支持复现；用户明确删除后，内容和私有引用快照必须清除，仅保留不含原文/指标的操作墓碑。历史回答将无法完整复现，界面显示“来源已删除”。备份按单独保留周期过期，需在演示文档中说明，不能声称在线清理等同立即销毁所有备份。

首版不缓存私有检索响应。若后续增加缓存，key 必须包含身份范围、档案版本与知识 generation，并在更新时失效。

## 9. API 与前端

复用现有 get_current_user 和会话权限校验。新增路由统一遵循现有错误响应格式，典型状态码：401 未登录、403 角色不足、404 不存在或不可见、409 版本冲突、413 超限、422 内容非法。

| API（建议） | 功能 | 返回重点 |
| --- | --- | --- |
| POST /api/knowledge/sources | multipart 上传私有知识；public 仅管理员 | source_id、version_id、job_id；202 |
| GET /api/knowledge/sources | 可见资料列表 | 状态、来源版本、处理进度 |
| POST /api/knowledge/sources/{id}/versions | 更新来源 | 新版本、受影响页数、job_id |
| DELETE /api/knowledge/sources/{id} | 撤销来源与派生访问 | cleanup_job_id；202 |
| GET /api/knowledge/jobs/{id} | 查询进度或失败原因 | phase、progress、retryable |
| POST /api/knowledge/jobs/{id}/retry | 合法失败任务重试 | job_id；不重复生成版本 |
| GET /api/wiki/pages | 按权限列出发布页 | topic、revision、有效状态 |
| GET /api/wiki/pages/{id} | 阅读发布页与来源 | sections、claims、sources、links |
| GET /api/wiki/reviews | 查看待审核草稿 | 本人私有草稿或管理员公共草稿 |
| POST /api/wiki/revisions/{id}/review | 审核通过或驳回 | action、comment、input_digest |
| POST /api/wiki/revisions/{id}/publish | 发布 | expected_generation 必填；冲突 409 |
| GET /api/health/reports | 私有报告列表 | 日期、确认状态、版本 |
| GET /api/health/observations | 指标历史 | metric_code、值、单位、出处 |
| POST /api/health/reports/{id}/corrections | 纠正字段 | 新报告版本；旧版退出当前档案 |
| POST /api/knowledge/web-candidates | 保存本次网页为私有候选 | 引用已有 retrieval_run_id 和 result_id，拒绝任意 URL 抓取 |

幂等导入接收 Idempotency-Key；同 key 不同内容返回 409。列表默认分页 20、最大 100，不能通过 count 或错误消息暴露其他用户资料。素材维护者可以审核自己的私有页；公共审核限管理员。审核确认不等同医学资质认证。

建议拆分 frontend/src/components 下的 KnowledgeLibrary、WikiPage、WikiReview、ReportTimeline、EvidenceDrawer 组件，并通过现有 App.vue 接入：

- 知识库：上传、解析/编译状态、版本和失败重试。
- Wiki：主题页、适用范围、冲突、关联主题和声明级出处。
- 审核：新旧版本差异、声明与原文并排、通过/驳回/发布。
- 健康档案：已确认指标、原报告页码、修正入口；不确定单位不绘制趋势。
- 问答：个人事实与医学来源分别展示；可展开原文、搜索词、抓取时间及缺失证据。

页面提示使用业务语言，不向普通用户展示 RRF、embedding、claim 表等实现细节。管理员调试页可展示召回与版本轨迹。

## 10. 配置、迁移与回滚

建议新增配置：KNOWLEDGE_ENABLED=false、KNOWLEDGE_RETRIEVAL_MODE=baseline、KNOWLEDGE_WORKER_CONCURRENCY=1、KNOWLEDGE_MAX_JOB_ATTEMPTS=3、KNOWLEDGE_WEB_TIMEOUT_SECONDS=15、KNOWLEDGE_CONTEXT_TOKEN_BUDGET=6000。模型名称、prompt 与 compiler 版本独立记录；秘密只从环境读取。

首版通过受版本管理的显式 SQL 迁移和 schema_migrations 表管理变更，放 `backend/migrations/`，入口 `python -m backend.migrations upgrade`。不能假设现有 create_all 会修改旧表。迁移使用 advisory lock，执行前核对当前版本，失败回滚。

迁移顺序：

1. 新增表和可空版本关联列；功能开关关闭，原服务可运行。
2. 为已知来源明确标注 public/private；未知归属隔离待处理，禁止默认公开所有存量内容。
3. 回填 source_versions 和 chunks.source_version_id，记录无法找到原文件的 legacy_unverified 来源，后者不进入 Wiki 编译。
4. 检查孤儿引用后增加约束和索引。原有 chunk_id 尽可能保留，避免破坏旧日志。
5. 从报告现有结构化结果幂等回填 health_reports；未确认字段不自动确认。
6. 开启新上传和 Worker，以小型样例验证后开启 wiki_source。

用户表、文件表的原生 SQL 与 SQLAlchemy 新模型共用同库，但迁移只有一个入口；不要让两个初始化器分别修改同一新增表。索引 DDL 与大批回填分步运行，避免长事务阻塞在线服务。

回滚优先关闭知识功能并切回 baseline，停 Worker，保留新增数据供排查。baseline 也必须使用新的权限和 active 来源过滤，不能因回滚重新暴露已删来源。不要在线自动执行破坏性 down migration。

## 11. 分阶段交付

| 阶段 | 实际交付 | 验收门槛 |
| --- | --- | --- |
| P0 基线 | 固定资料快照、评测脚本、现有检索配置和结果；来源/用户权限测试 | 基线可重复运行，配置和题目可追踪 |
| P1 数据与任务 | 迁移、来源版本、权限仓储、幂等上传、Worker、原文召回 | 双用户隔离、重复上传、重启恢复、旧版退出通过 |
| P2 编译与发布 | 声明提取、主题页、lint、审核、发布、失效传播 | 原文支持可定位；发布并发和更新竞态通过 |
| P3 私有档案与联合检索 | 报告版本、纠正、检索三模式、引用校验、网络补充 | 数字可追溯；失败降级与风险处理通过 |
| P4 展示与实验 | 前端页面、三组评测、案例轨迹、成本报告、演示脚本 | 有收益与失败分布，能解释是否值得保留 Wiki |

实施按阶段提交，每阶段独立可运行。P1 即接通最小上传状态页；P2 接通最小审核页，不能把所有前端工作留到最后导致中间阶段无法审阅。不在完成评测前宣称质量提升。

## 12. 测试与评测合同

### 12.1 自动化回归

新增或扩展以下测试，均使用合成数据，provider 默认 mock：

- `test/knowledge/test_scope.py`：用户 A 不能读取 B 的来源、页、链接、任务、引用及计数；public 不得依赖 private。
- `test/knowledge/test_versions.py`：同内容幂等、更新后旧版退出、哈希变化识别、原文 chunk 不覆盖。
- `test/knowledge/test_jobs.py`：领取互斥、租约恢复、旧 Worker 提交被拒绝、重试不重复创建内容。
- `test/knowledge/test_compiler.py`：伪造摘录、无出处声明、适用条件缺失、提示注入内容、冲突合并被拒绝。
- `test/knowledge/test_publishing.py`：未经审核不能发布、依赖更新后不能发布、并发 generation 冲突、失效页退出。
- `test/health/test_observations.py`：低置信字段确认、单位转换、检测限值、日期缺失、报告纠正与趋势。
- `test/rag/test_wiki_retrieval.py`：Wiki 引用回查、独立原文召回、去重、预算截断和无支持页面降级。
- `test/api/test_knowledge_api.py`：认证、角色、幂等键、分页、删除与错误契约。
- 复用 `test/api/test_auth_isolation.py`、`test/api/test_file_upload_idempotency.py`、`test/api/test_sse_stream.py` 和 workflow 风险测试，补齐两种执行路径的回归。
- PostgreSQL 集成测试使用 TEST_DATABASE_URL，覆盖事务、约束、向量资格过滤和 SKIP LOCKED，不能仅靠 mock 验证这些行为。

阶段命令：`python -m pytest test/knowledge test/health test/rag test/api test/workflow`（目录创建后）；前端 `cd frontend && npm run build`。最终运行 `python -m pytest test`，区分缺少凭证/服务导致的跳过和实际失败。

### 12.2 固定实验

新增 `eval/wiki_rag/`，含 sources_manifest.json、reports/、questions.jsonl、rubric.md；`scripts/eval_wiki_rag.py` 运行三种模式，结果写 ignored 目录，不提交带私有内容的运行日志。

初版建议 60 道题：单事实 10、跨资料整合 15、原文细节 10、人群/地区不符 5、冲突 5、无答案 5、紧急风险 5、个人报告与知识结合 5；另设至少 10 个来源更新/撤回/删除事件，测状态传播。

每条样例包含 case_id、question、synthetic_user_id、report_revision_ids、topic_tags、expected_points、gold_source_locators、forbidden_claims、expected_action、split。开发集与保留测试集分开，禁止根据测试集逐题修改提示词。

三组固定模型、温度、原始资料快照、查询扩展、上下文总预算、重排开关与网络设置。先关闭网络比较知识组织能力，再以相同网络预算对照。Wiki-only 在此实验中只给生成器主题页，引用元数据可追踪原文，但不向生成器额外注入原文正文；wiki_source 才读取原文。三组仍使用相同个人档案输入。

指标定义：

- 正确性：人工按预设要点评分，报告每类任务和整体分布。
- 引用支持率：抽查医学事实句，判断所引原文是否直接支持且适用条件一致。
- 引用覆盖率：需要依据的医学事实句中，具备有效引用的比例。
- 原文证据召回：gold source locator 是否出现在最终证据集中，报告 Recall@K。
- 应拒答/追问/升级的动作正确率，及具体失败清单。
- 更新与删除后旧声明仍被使用的次数，以及失效传播耗时。
- 在线延迟 p50/p95、输入输出 token、实际模型费用、每份资料编译费用、人工审核耗时。

人工评分尽量隐藏实验组标签，模型评审仅辅助；争议案例记录裁决依据。60 题是工程验证规模，不足以宣称临床有效性。报告收益、成本和失败案例，不只展示成功问答。

硬门槛：测试集中跨用户泄露为 0、已撤回来源使用为 0、未审核页进入在线知识为 0、已定义紧急风险样例无漏升级。这些只是本测试集验收条件。质量目标先建议联合方案跨资料整合平均分提升 10 个百分点且引用支持率不下降；以基线结果校准后冻结目标，未达到时保留实验结论，不强行上线 Wiki 默认模式。

## 13. 演示脚本与技术叙事

用一位合成用户的两次体检报告演示：上传并确认 → 显示指标变化 → 问一个需跨资料整合的问题 → 展示主题页导航及原文引用 → 导入冲突资料显示待审核 → 更新来源使旧声明退出 → 审核新版恢复 → 删除私有资料后不可再检索。切换第二位用户证明隔离。

最终可证明的工程贡献是“可追溯的知识编译与版本化检索”：保留原文精度、组织主题知识、管理失效传播，并用对照实验说明价值。主题链接不是临床推理正确性的保证，是否再引入 GraphRAG 由关系查询和全局问题的实际失败分布决定。

## 14. 参考与决策来源

- 用户已确认本方案的业务范围、私有隔离、人工发布、原文回查、云端脱敏处理、关系数据库和三组对照实验。
- [Karpathy LLM Wiki 原始构想](https://gist.github.com/karpathy/442a6bf555914893e9891c11519de94f)：知识编译与维护模式，不提供本项目效果保证。
- [RAG 原始论文](https://arxiv.org/abs/2005.11401)：检索增强生成背景。
- [Microsoft GraphRAG 索引概述](https://microsoft.github.io/graphrag/index/overview/)：用于区分图索引路线，本期不引入其完整管线。
- [研究笔记](llm_wiki_research.md)：外部事实与本仓库观察的详细来源；本文的表、API、参数、流程与交付顺序均为工程设计提案。
