# HealthConsultant 技能系统设计

2026-12-14 · 设计已确认，功能待实施。本文定义行为和接口，[迭代计划](agent_skills_iteration_plan.md)给出 S1–S8 的交付文件、测试和回退方案。

**目标**是让用户用自然语言或显式标签发起一项健康咨询任务，在同一对话中追问、查看进度、暂停和继续。一个任务可以组合多个技能。用户可把确认过的目标保存为跨会话计划，也可把自己的流程保存为私有技能。

已确认的范围包括 11 个业务技能、1 个创建器、三级加载、手动与自动选择、组合执行、四层记忆、受控资源、Codex 风格界面、版本管理和独立评测。下文的字段名、限额、开关和表结构是首版技术提案。示例均为合成数据。

## 1. 从现有代码接入

核对基线为 `c2d0cbb` 加 2026-12-14 工作区中的并行修改。I6–I9 的合并状态见[现有迭代记录](code_iteration_plan.md)。实现时以合并后的实际接口为准。

| 接入点 | 工作区现状 | 设计决定 |
| --- | --- | --- |
| [主图](../backend/workflow/medical_graph.py)与[决策器](../backend/workflow/autonomous.py) | 风险检查和意图路由后进入 decide → execute_action → observe 循环，最后校验证据、复核风险与回答 | 保留 LangGraph 的控制权，在可继续的分支加入流程选择与加载 |
| [执行层](../backend/workflow/action_runtime.py) | 运行时注册五种 Python 能力，按状态开放，三类任务有强制执行要求 | 保留现有类、注册表、执行器、DAG 和安全检查。文中把可执行能力称为 Tool |
| [独立临床流程](../backend/skills/pipeline.py) | 另有 clinical_reasoning 适配器，主图直接走回答节点 | 继续由主图汇总和审核，避免同一轮生成两份答案 |
| [消息入口](../backend/api/routes.py)与[事务](../backend/workflow/turns.py) | 同步和 SSE 共用发送逻辑。请求摘要只含正文和附件，会话按 generation 条件提交 | 扩展同一请求、重放和事务边界，禁止技能自行写对话 |
| [前端](../frontend/src/App.vue)与[进度事件](../backend/workflow/progress.py) | 四个模式主要改变界面，执行记录按 step 合并 | 把选择传给后端。每次执行分配独立标识，保留已有消息和来源展示 |

**示例任务**　用户选择「报告解读」「医学循证」「健康规划」，附上一份已确认报告。系统先检查权限和风险，再读取允许使用的指标。循证步骤根据这些指标生成通用主题，先查本地资料。规划步骤还缺用户目标时，先问目标并保存等待状态。用户下一轮补充目标后，系统重新核对资料版本和授权，生成计划草稿。用户确认后才写入长期计划。任何一步发现紧急风险都转入现有紧急处理分支。

## 2. 技能目录与完成条件

每行对应 `skills/<name>/SKILL.md`。触发条件同时用于选择器说明和评测正例。所有医学内容均受第 4 节的安全规则约束。

| name | 显示名称与触发场景 | 必要步骤与结束条件 |
| --- | --- | --- |
| `symptom-interview` | 症状追问。用户描述不完整，仍有影响下一步的问题 | 复用已答内容，每轮只问当前能回答的问题。生成已知、未知和用户纠正项，必要时交给分诊 |
| `symptom-triage` | 症状分诊。用户询问就医方向或紧迫程度 | 先检查风险，缺信息时请求追问，给出有依据的就医方向与适用限制，禁止确诊 |
| `report-analysis` | 报告解读。用户指定报告或要求比较历史指标 | 调用 report_reader，核对确认状态、日期、单位和来源。列出可核实的指标及不可比较项，缺附件时请求补充 |
| `medical-research` | 医学循证。用户需要证据或其他技能需要核实资料 | 先用 rag_retrieval，符合条件时补充 web_search。输出可核对的引用，证据不足时明确说明 |
| `medication-guidance` | 用药指导。用户询问包装、药品身份或安全信息 | 调用 medicine_reader，未唯一核验时补问。仅返回核验范围内的信息，禁止开方和擅自调整剂量 |
| `mental-support` | 心理支持。用户表达情绪困扰或存在危机信号 | 调用 mental_support，按评估转紧急、待审核或已审核支持分支。缺审核结果时禁止放行 |
| `visit-preparation` | 就诊准备。用户需要整理面诊信息 | 从用户确认的材料整理时间线、携带资料和提问清单，标出待补项 |
| `health-profile` | 健康档案。用户提出新增、核对或纠正个人事实 | 展示字段、来源和差异，逐项确认后写入。拒绝时丢弃草稿，报告纠正复用原入口 |
| `health-planning` | 健康规划。用户提出跨周或分阶段目标 | 拆成目标、里程碑、依赖和待决问题。展示草稿，确认后保存，可跨会话继续 |
| `lifestyle-coaching` | 生活方式管理。用户需要把目标转成可执行习惯 | 结合用户约束提出可选行动及复盘方式，用户选定后才更新计划 |
| `follow-up` | 复诊随访。用户回来复盘或补充变化 | 比较经授权的上次记录与本次信息，重新检查风险，确认后记录进度和下一步 |
| `skill-creator` | 技能创建器。用户明确要求创建、修改或回滚技能 | 生成私有草稿和权限差异，校验并预览，用户确认后发布新版本。取消不改变生效版本 |

例如，只问某个名词的含义可以直接检索，无需启动完整追问。上传文件但未说明意图时先澄清用途。复盘已有计划优先用 follow-up，新目标用 health-planning。普通聊天允许选中零个技能。长期计划只在用户打开或要求继续时推进，定时通知没有包含在本轮范围内。

## 3. 文件协议和渐进式加载

### 3.1 官方包

仓库根目录的 `skills/` 存放受版本控制的业务流程。与 `backend/skills/` 的 Python 类分开部署。下面是一个最小可验证的流程示例。字段是本项目协议，借鉴 Codex 的技能组织方式。

```markdown
---
name: report-analysis
display_name: 报告解读
description: 用户要求解读已上传的检查报告或比较已确认的历史指标时使用。仅询问术语时走医学循证。
version: "1.0.0"
invocation: both
tools: [report_reader]
children: [medical-research]
resources:
  - references/comparison.md
  - assets/summary.md
---

1. 检查本轮可用报告。缺报告或字段待确认时，请求补充并暂停。
2. 用 report_reader 读取结构化报告。比较多份报告时才读取 references/comparison.md。
3. 需要解释指标含义时请求 medical-research，并保存证据编号。
4. 按 assets/summary.md 整理指标、来源与局限。缺少证据时明确标记。

完成条件为每个引用的数值都有来源，待确认项未参与比较，输出交给主图复核。
```

- `name` 与目录名相同，使用小写字母、数字和单连字符，首字符为字母，最长 64 个字符。官方标识为 `official/<name>`，私有标识为 `user/<uuid>`，展示名不能充当授权标识。
- `version` 是发行版本字符串。同一标识和版本的内容不可变，用清单、正文和声明资源的内容摘要核验。官方版本随镜像发布，私有版本见第 7 节。
- `invocation` 可取 `both` 或 `explicit`。创建器和新建私有技能默认 explicit。用户明确点击、手动指定或确认创建意图后才进入。私有技能可由所有者单独开启自动匹配。
- `tools`、`children` 和 `resources` 是申请范围。官方子技能短名解析到 official 命名空间。私有流程引用完整标识。资源路径相对技能根目录，拒绝绝对路径、目录穿越、符号链接和未声明资源。
- 用受限 YAML 安全加载器和 Pydantic 校验头部，拒绝重复键、别名扩展、未知字段、空正文、重复标识、缺失引用及循环依赖。建议头部上限 8 KiB、正文 32 KiB、单个文本资源 64 KiB。构建时校验全包，运行时隔离损坏项及其依赖者，保留基础咨询和风险处理。
- `references/` 说明操作规则，`assets/` 存放输出模板。医学证据统一从现有知识库和可信检索获得。官方 `scripts/` 只能通过审核后注册的固定 Tool 入口执行，使用有类型的参数、最小权限和超时。禁止从模型输出或用户包动态导入代码、执行命令或访问任意路径。

### 3.2 上下文预算

| 层级 | 加载时机 | 提供给模型的内容 |
| --- | --- | --- |
| L1 目录 | 初始化官方索引，按当前用户合并已发布且启用的私有条目 | 标识、名称、描述及触发条件。自动选择只看允许自动调用的候选 |
| L2 流程 | 手选、恢复或自动匹配通过校验后 | 当前步骤所需的 SKILL.md 正文、允许的动作和完成条件 |
| L3 资源 | 命中明确分支时按资源标识读取 | 所需参考段落、模板或受控工具的结构化结果 |

构建期可完整检查文件。运行期只把匹配内容放入模型上下文。官方缓存按版本与摘要分区，私有缓存额外按用户隔离，禁用、发布、删除或权限变化时失效。会话和健康信息不进入共享缓存。上下文过长时先裁剪可选参考，保留强制约束、待答问题和证据定位。无法容纳必要材料时分步处理并说明缺口。

## 4. LangGraph 执行与安全边界

```text
输入与权限 → 风险预检 → 意图路由 → 选择和加载流程 → decide
                                                     ├─ load_skill → 校验并加载 → decide
                                                     ├─ call_tool → execute_action → observe → decide
                                                     ├─ ask_user → 保存待答问题 → 本轮结束
                                                     ├─ escalate → 现有紧急分支
                                                     └─ answer → 完成检查 → 证据校验 → 风险复检
                                                                         → 生成 → 审核 → 提交
```

图中只展开正常路径。保留权限拒绝、路由澄清、无证据、药品待确认、审核等待、执行失败等已有出口。风险处理不依赖技能目录、选择器或剩余预算。命中紧急分支时停止后续普通工作，丢弃尚未确认的写入意图，禁止用技能提示覆盖紧急输出。

### 4.1 选择与动作

1. 从登录身份、对话、原始正文和附件计算现有路由与强制任务。显式选择优先于自动匹配，但不能降低风险等级或覆盖强制任务。路由需澄清时保留显式选择，下一轮继续。
2. 未手选时先判断是否在回答已有待答问题，再结合 L1 描述、意图和当前可用输入做语义匹配。首版复用现有模型的结构化决策，不引入向量服务。目标冲突时询问用户，无匹配回到基础咨询。显式请求不可用时指出缺失项，禁止静默换成其他技能。
3. `MedicalGraphState` 新增 `requested_skills`、`skill_plan`、`active_step_id`、`skill_run`、`budget`。流程节点引用固定的 skill_id 和 version，工具节点引用 tool_name。旧决策 `call_skill + skill_name` 在适配层转换成 `call_tool + tool_name`，保持现有 SkillResult 和安全检查可用。
4. 模型可提议加载已声明的子技能、执行工具、追问、升级或结束。服务端检查动作类型、权限、依赖、输入和完成条件。追问只传递经检查的问题，不能夹带未经审核的医学结论。非医疗管理操作走结构化预览与确认，涉及健康建议的混合请求仍经过主图审核。
5. `answer` 先过 completion_gate。当前轮必需的工具缺失时由代码补执行。每个请求目标都要有完成、待补充或明确失败的结果。只允许通过证据和风险检查的回答进入最终输出，统一保留来源与限制。

### 4.2 合并、并行和预算

- 为手选的每个技能建立根节点，按实际需要展开子技能。声明 children 只允许引用，避免把所有可选分支都展开。为依赖排序，拒绝缺失节点、重复 ID、跨用户引用和递归。相同版本、输入、授权范围与证据快照一致的只读操作可合并，保留所有父节点关系。
- 复用 TaskDAGScheduler 执行已就绪、互不依赖的只读工具。不同查询由各自的 SkillContext 承载，禁止把整个批次共用的查询传给不同工具。主图串行合并结果，按计划顺序生成引用，不按网络返回顺序编号。需要确认的写入逐项串行提交。
- 首版建议每次消息最多 3 个手选根、3 层深度（根为 1）、6 个不同流程节点、2 个并发只读工具。保留每轮 5 次工具调用上限，批量按实际工具数计，重试受执行器策略约束。另设最多 12 次决策，防止反复加载。为强制任务留出额度，最后一次调用后仍允许完成检查。取消、超时或超额都要有可见结果，禁止无限重试。
- 可选分支失败时说明未覆盖部分，强制分支失败时走现有阻断路径。组合请求中一旦出现紧急结果，优先处理，取消可取消的任务，忽略迟到的普通结果。必需任务按任务和输入范围检查成功，不能让另一份附件或另一个目标的成功记录代替。

### 4.3 权限和证据

| 场景 | 代码必须保证的行为 |
| --- | --- |
| 报告、药品和心理支持 | 沿用 REQUIRED_SKILLS、execution_query、safety_result_branch 和 completion_gate。必要任务取原始输入，保留紧急优先、失败阻断、身份待确认及专业待审分支。禁用业务流程也不能禁用这些检查 |
| 工具授权 | 每次调用取服务端允许范围、用户授权、当前状态资格、技能声明和父级委托范围的交集。父级可委托获准子技能执行其声明范围，不能据此自己直接使用子技能工具。强制检查由主图独立执行 |
| 本地与联网 | 保持当前检索模式。仅在已开启、已尝试本地、本轮尚未联网且没有证据时开放 web_search。沿用通用主题查询和可信站点过滤，禁止发送用户原文、个人档案、聊天历史或附件 |
| 附件 | 每轮重新验证归属、有效期、确认状态和修订号。沿用 safe_files 的云端授权与字段白名单。现有过滤可能只留下报告指标，药盒图片不可用时请求文字核验或给出限制，不绕开过滤 |
| 不可信输入 | 私有技能、资源、检索内容和工具结果只作受限数据，不能声明系统权限、修改路由或授予写入权。引用必须回到已授权原始资料。结构化结果经校验后才能复用 |
| 审核与输出 | 禁止把生成内容当作诊断或处方。审核失败或不可用时保留保守出口。进度、日志和评测只记录允许字段，排除原始提示、模型推理、凭证、OCR 全文与私人事实 |

## 5. 四层记忆与数据模型

| 层级 | 作用域 | 保存与清理 |
| --- | --- | --- |
| 对话记忆 | 用户 + 会话 | 复用 messages、agent_session_state 和 retained_history，保留现有重置和附件历史隔离语义 |
| 技能进度 | 用户 + 会话 + run_id | 保存版本、步骤、待答字段和必要引用。已结束时清空临时答案与草稿，删除对话时级联清理 |
| 健康档案 | 用户 | 报告指标继续由 health.service 读取和纠正。新增个人事实须展示来源、获得确认，支持查看、纠正、撤销与删除 |
| 长期计划 | 用户 + plan_id | 保存用户确认的目标、里程碑、依赖和决策历史。跨会话显式打开，支持暂停、完成和删除 |

**技能状态**　本节数据库中的 run_id 指向 skill_runs.id，对外统一命名为 skill_run_id。新建时分配 run_id，进入 `running`。追问转 `waiting_input`，待保存预览转 `waiting_confirmation`，暂停转 `paused`。恢复要校验所有权、版本、前置材料和用户新输入，成功后回到 running。终态为 `completed`、`cancelled`、`failed` 或 `escalated`。紧急升级后停止当前流程，用户下一次发言重新预检。待专业审核使用独立的 `waiting_review` 状态。只有服务端取得对应的有效审核结果后才允许继续，用户点击确认不能解除。

同一会话最多有一个前台组合任务。切换话题时先保留待答项，明确选择新任务则暂停旧任务。刷新只恢复已提交进度，未提交推理不在后台自动重跑。暂停在步骤边界生效，取消使旧版本无法提交。中断后的在途状态通过短期租约识别，超时后提示重试。断开 SSE 只表示连接断开，由服务端最终状态决定是否已完成。

### 5.1 PostgreSQL 增量迁移

沿用 [迁移运行器](../backend/migrations/runner.py)。新增表使用现有用户和会话 ID 类型，业务主键使用 UUID，时间用 timestamptz。可变记录携带递增的 revision 和 updated_at。下表是列与约束提案，具体迁移号按落地时的历史顺序分配。

| 阶段与表 | 关键列 | 必须实现的约束 |
| --- | --- | --- |
| S4 skill_runs | id, user_id, conversation_id, status, revision, graph_json, pending_json, lease_until, last_request_id | 会话与所有者联合校验，删除会话级联清理。部分唯一索引限制每个会话的前台任务 |
| S4 skill_run_steps | run_id, step_id, skill_id, version, digest, depends_on, status, result_refs | 主键 (run_id, step_id)，父任务删除级联。依赖图入库前校验 |
| S4 skill_dependencies | run_id, step_id, file_id, file_revision, source_version_id | 每行记录一项依赖，对 file_id 和 source_version_id 建反查索引。删除源前先使受影响状态失效 |
| S5 skill_preferences | user_id, skill_id, enabled, allow_auto | 联合主键。偏好仅作用于该用户，无权修改官方清单和强制策略 |
| S6 health_facts | id, user_id, field, value_json, source_ref, confirmed_at, revision | 限定字段类型，保留确认时间。报告值引用原指标，避免重复存储 |
| S6 health_plans / plan_items | id, user_id, goal, status, revision / id, plan_id, title, status, depends_on, position | 子项归属同一计划，依赖无环，删除计划级联清理 |
| S6 plan_decisions | id, plan_id, item_id, decision, source_refs, confirmed_at, request_id, change_index | 记录每次已确认的变更。按计划、请求和变更序号去重，源失效后清理派生内容 |
| S7 user_skills / user_skill_versions | id, user_id, slug, active_version, revision / skill_id, version, definition_json, digest, created_at | 用户内 slug 唯一，禁止冒充官方名。版本只追加，发布指针引用同一技能的版本 |
| S7 skill_drafts | id, user_id, skill_id, base_revision, definition_json, expires_at | 未确认草稿不可执行，取消或过期后清理，发布时检查基础版本 |

所有读写从登录上下文取得 user_id，客户端传入的 ID 只用于定位。会话和资源使用带所有权条件的查询及外键。JSON 字段使用显式白名单模型，避免序列化整个图状态、工具响应或模型会话。

### 5.2 原子提交、重放与失效

1. 接收时验证权限，规范化请求。旧请求无新增字段时保留原摘要算法。新请求摘要覆盖正文、附件、有序技能选择、任务操作、目标版本及所选计划。相同会话、request_id、摘要的重放返回已提交结果，相同键不同内容返回 409。重放前仍需检查当前访问权限。
2. 从 S4 开始，先在短事务登记请求和租约，同时锁定本轮流程版本、会话 generation、任务 revision 与来源修订快照。用独立 `skill_requests(conversation_id, request_id, fingerprint, run_id, lease_until, status, response_message_ids)` 的 (conversation_id, request_id) 唯一键防止并发重复执行。相同请求在途时返回可查询的进行中状态。推理期间不持有数据库连接。
3. 扩展 turns.finish，在同一短事务按条件更新会话和任务，重新检查授权、文件、来源、技能启用状态与租约，提交消息、引用、公开进度、任务状态及重放结果。重放关联原响应消息 ID，避免误取会话最后一条。冲突整体回滚，返回 409 并提示刷新。确认类独立写接口使用相同的所有权、幂等键和 revision 检查。
4. 更新 [006_history 对应的失效逻辑](../backend/migrations/006_history.sql)时追加迁移。把 forget_context、报告修订、删除、资料撤回及用户取消授权传播到依赖步骤、缓存和重放数据。长期对象只保留独立确认且仍有权使用的信息，依赖失效的数据删除或标记待重新确认。清空对话上下文时同步失效未完成进度。
5. 计划跨会话打开时只读取用户选中的计划。展示里程碑、已定决策、待决问题和当前可推进项。完成前置项后才开放依赖项。草稿、临时推断和未授权的报告不会自动写入长期档案。计划保存与云端处理分别征求授权。
6. 保存档案和计划时，服务端先给出结构化差异和 preview_digest。写请求携带该摘要、expected_revision、Idempotency-Key 和待确认内容，由服务端按当前用户、对象和来源版本重算摘要。用户修改预览后需重新确认。用 skill_mutations(user_id, request_key, fingerprint, object_id, revision) 记录写入结果，前两列构成唯一键，重复请求只返回原结果。

## 6. API 与事件契约

所有路径以 `/api` 为前缀，沿用当前登录依赖。请求和响应模型集中在 `backend/schemas.py`。沿用 Express 的通用代理、Authorization 和 Idempotency-Key 转发。下列新增接口按计划逐阶段开放。

| 方法与路径 | 行为 |
| --- | --- |
| GET /skills | 返回可见条目的 skill_id、name、display_name、description、version、origin、enabled、invocation 与功能开关。禁用项仅供管理页展示 |
| GET /skills/{scope}/{key} | 返回可展示说明、所需权限和资源摘要。私有正文仅所有者可见，不提供任意文件读取 |
| PUT /skills/{scope}/{key}/preferences | 设置 enabled 和 allow_auto，执行前校验官方策略上限 |
| POST /conversations/{cid}/messages 和 POST /conversations/{cid}/messages/stream | 在现有同一路由的普通及流式变体中扩展 MessagePayload。控制操作不依赖发送空消息 |
| GET /conversations/{cid}/skill-runs | 返回当前与暂停任务的公开摘要、待答问题和 revision |
| POST /conversations/{cid}/skill-runs/{rid}/actions | 接收 pause、resume 或 cancel 和 expected_revision，返回更新后的状态。恢复后等待用户继续输入 |
| POST /health-plans/preview，GET、POST /health-plans，GET、PATCH、DELETE /health-plans/{id} | 列出、确认创建、读取、确认修改或删除计划，变更携带里程碑与决策差异 |
| POST /health-facts/preview，GET、POST /health-facts，PATCH、DELETE /health-facts/{id} | 读取或确认写入个人事实。报告指标仍走 /health-records 相关接口 |
| POST /skill-drafts，GET、PUT、DELETE /skill-drafts/{id} | 创建、预览、修订或取消草稿，返回校验结果、权限与差异 |
| POST /skill-drafts/{id}/publish | 提交已预览的摘要和基础版本，确认后生成新的私有版本 |
| GET /skills/user/{id}/versions，POST /skills/user/{id}/rollback，DELETE /skills/user/{id} | 列出历史、确认回滚或删除，撤销失效版本的执行资格 |

### 6.1 消息样例

```json
{
  "request_id": "demo-turn-001",
  "content": "帮我解读这份报告，再查一下相关资料。",
  "file_ids": ["demo-file-01"],
  "requested_skills": ["official/report-analysis", "official/medical-research"]
}
```

新增字段均可省略。空选择表示允许自动匹配。继续任务时携带 `skill_run_id` 和 `expected_revision`，跨会话打开计划时传 `plan_id`。正文仍需非空。手选标签只放在结构化字段，保留用户自然语言原文。客户端不提供执行权限、脚本、风险级别、审核结论或用户 ID。

成功响应沿用 answer、messages、conversations，并在对应 assistant 消息的 metadata 增加 `skill_run_id`、`skill_status`、`skill_revision`、`selected_skills` 和扩展后的 `execution_steps`。保留现有来源、风险及 response_status。已有 metadata.run_id 用于检索追踪，不能复用为技能任务 ID。

### 6.2 SSE 与错误

保留 `start → progress* → delta* → done`，异常使用 error。progress 表示实际执行事件，delta 仍在最终提交后发送。不得提前流出未审核的医学回答。

```json
{
  "type": "progress",
  "step": "execute_action",
  "step_id": "turn-001-step-03",
  "parent_step_id": "turn-001-step-01",
  "skill_id": "official/report-analysis",
  "seq": 6,
  "label": "读取已确认的报告指标",
  "status": "completed"
}
```

以消息和 step_id 更新同一次调用，用 seq 丢弃迟到事件。多次进入同一节点分配不同 ID，旧消息缺 ID 时按 step 兼容。公开进度沿用 running、completed、failed，等待与暂停从 skill_status 呈现。done 以已提交消息为准。中途断开先拉取消息和任务状态，重试复用原 request_id 与原始载荷。

同一请求仍在执行时返回 202 和任务标识，SSE 用 done 携带相同的进行中状态，不产生回答 delta。客户端查询任务摘要，不重发新请求。未登录返回 401，越权或不存在的私有资源统一返回 404，版本冲突、重复键内容变化或待确认返回 409，非法选择、依赖环及超限返回 422。流已建立时用 error 携带等价 status、稳定 code 和安全提示。紧急、身份未核验与待审核属于业务分支，不能当作可重试的网络错误。

## 7. 私有 Skill Creator

1. 用户描述流程，创建器收集触发语、所需输入、步骤、输出和停止条件。生成结构化草稿，只允许从已授权清单中选取子技能、只读工具和模板。
2. 服务端逐项校验，生成可读的 SKILL.md 预览、权限清单和版本差异。私有步骤使用受限动作枚举。正文只能提供任务描述，不能变成系统指令。禁止上传可执行脚本、声明任意网络地址、引用别人的私有资源或自动扩大权限。
3. 用户确认当前摘要后发布。新版本不可覆盖旧记录。回滚复制指定历史内容，经当前权限和依赖规则重新校验后发布为新版本。取消、校验失败或版本冲突都保留现行版本。
4. 已开始任务固定具体版本，发布新版本不改变在途流程。原版本被禁用、删除、撤权或缺失时暂停，展示差异并由用户选择新版本重新开始。禁止从失效缓存继续执行。

## 8. Codex 风格前端

保留安康品牌、对话侧栏、附件确认、知识库与报告时间线。主区采用单列对话、底部输入框、行内标签、紧凑的可折叠执行记录。用一个技能选择器替换原先仅影响展示的四个模式。保留快捷入口，点击时也写入同一选择状态。

```text
侧栏                         当前对话
＋ 新对话                    ▾ 使用了 报告解读、医学循证
◇ 技能                        ✓ 读取报告指标
▤ 健康计划                    ✓ 检索本地资料
对话记录                       · 等待补充目标

                             想优先改善哪一项生活习惯？

                             ┌─────────────────────────────────┐
                             │ [报告解读 ×] [医学循证 ×]        │
                             │ 输入消息，$ 选择技能，/ 查看命令 │
                             │ ＋ 附件      ◇ 技能           ↑ │
                             └─────────────────────────────────┘
```

- **选择**　输入框内在词首输入 `$` 搜索技能，`/` 打开含技能、继续计划和创建技能的菜单。按中文名称、英文名和描述过滤。上下键移动，Enter 选择，Esc 关闭。输入法组词期间不触发发送。粘贴正文、金额和路径不自动变成调用。移动端提供点按入口。
- **发送**　标签支持删除、去重和多选。空正文时引导输入任务。选择是本轮草稿，发送成功后清理。等待中的流程单独显示「继续」「暂停」「退出」。删除草稿标签不等于取消运行中的任务。
- **执行**　运行中显示当前公开步骤，完成后收起成一行，可展开查看实际动作和来源。失败与待确认展示下一步。紧急提示保持展开，优先于轨迹和普通内容。只有存在可靠时间戳时才显示耗时。
- **隔离**　草稿、附件、选择和流式事件按用户与会话隔离。切换时重置或恢复对应状态，注销清空缓存，拒绝迟到响应。刷新从服务端恢复任务。隐私文案区分本轮附件、已保存档案和长期计划。
- **管理**　侧栏「技能」按官方与个人分组，提供详情、启停、创建、编辑、历史和回滚。官方定义只读。计划页展示里程碑、待决问题和恢复入口。窄屏使用抽屉，键盘焦点可返回输入框，状态同时提供文本和可访问名称。

## 9. 验收入口

以[迭代计划](agent_skills_iteration_plan.md)中的阶段测试和 S8 评测为准。先验证单条报告解读路径，再扩大技能范围。集成测试要证明用户显式选择确实改变了执行步骤，切换会话不会带入上一份附件，任一技能组合都无法跳过原有安全分支。
