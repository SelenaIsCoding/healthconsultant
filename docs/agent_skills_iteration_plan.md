# HealthConsultant 技能系统迭代计划

2026-12-14 · S1–S8 均待实施。范围和接口以[技术设计](agent_skills_design.md)为准。本文供每轮开发、审查和验收使用，命令是未来的验证步骤，不代表已经运行。

## 交付顺序

| 阶段 | 前置条件 | 可现场演示的结果 | 状态 |
| --- | --- | --- | --- |
| S1 发现与加载 | 现有执行层可读 | 只加载命中流程及指定资源 | 待实施 |
| S2 主图接入 | S1，合并后核对 I1、I7、I8 | 手动和自动选择都能完成单轮咨询 | 待实施 |
| S3 业务流程 | S2 | 11 个官方技能可校验、可路由，有独立样例 | 待实施 |
| S4 组合与恢复 | S2、S3，I7 会话事务 | 组合任务暂停、刷新、恢复，支持安全并行 | 待实施 |
| S5 聊天交互 | S4 的 API 和进度合同 | 输入框选技能、查看执行过程、管理启停 | 待实施 |
| S6 长期任务 | S4、S5，I7 档案与授权 | 确认保存计划，在另一个会话继续 | 待实施 |
| S7 私有创建器 | S4、S5，复用 S6 确认交互 | 预览、发布、使用、修改和回滚私有技能 | 待实施 |
| S8 评测与发布 | S1–S7，参考 I9 评测方法 | 可复跑的对照结果、浏览器验收和回退演练 | 待实施 |

每轮先补一条能复现缺口的测试，再实现对应行为。阶段结束记录实际提交、验证命令、通过数、跳过项、截图或报告和遗留问题。测试替身、真实服务和人工评审分开记录。不要用已有 I0–I9 的测试结果替代本计划的验收。

### 并行开发和发布约定

- 开始时运行 `git status --short`、`git rev-parse --short HEAD`，核对[现有计划](code_iteration_plan.md)和目标文件的最新改动。未合并的 turns、health、Wiki、App.vue 等按当前工作区接口复核。只修改当轮所需部分，不整文件覆盖并行变更。
- 新增配置在 `.env.example` 和部署说明中同步登记。建议主开关 `AGENT_SKILLS_ENABLED`，以及 `SKILL_COMPOSITION_ENABLED`、`SKILL_PLANS_ENABLED`、`SKILL_CREATOR_ENABLED`，初始均关闭。子开关依赖主开关。前端读取服务端能力，不自行判断是否开放。
- 关闭主开关时，旧消息继续走基础咨询，含显式技能的新请求返回可恢复的不可用提示。暂停新任务和相关写入，保留查看和删除已有数据的能力。回退不能跳过风险检查。
- 在 `backend/migrations/` 追加带序号的 SQL。当前工作区最高为 006，实施前重新分配，禁止改写已执行脚本。新表优先采用可向前兼容的增量变更。先在临时库验证空库、旧库升级、重复运行和失败回滚。运行器会检查历史前缀，回退应用时保留已应用的迁移文件，优先关闭开关。
- 验证只使用合成或匿名数据和隔离数据库。默认用模型、检索、审核与存储替身。需要外部服务的场景单独标注环境依赖，禁止把真实档案、密钥、日志、模型或向量文件写入仓库。

## S1　发现、解析与按需加载

**交付范围**　只实现官方包和索引，不修改用户请求路径。

1. 新增 `backend/skill_runtime/{__init__,models,discovery,validator,loader}.py`。按设计第 3 节定义不可变清单、索引、内容摘要与加载结果。复用 requirements.txt 已列出的 PyYAML 和 Pydantic。将文件读取集中到 loader。
2. 新增 `skills/report-analysis/SKILL.md` 和 `skills/medical-research/SKILL.md` 两个首批包，补齐前者声明的比较规则和模板。构建期检查引用闭包，运行期只读取所需正文与资源。增加 `python -m backend.skill_runtime.validate` 作为包校验入口，失败返回非零。
3. 修改 `Dockerfile`，将根目录 skills 复制到镜像。核对 `.dockerignore`、`compose.yaml` 的构建上下文和挂载。路径从应用目录解析，在不同工作目录下结果一致。
4. 新增 `test/skills/test_discovery.py`、`test/skills/test_progressive_loading.py`，用临时目录覆盖重复键、重名、未知工具、资源缺失、目录逃逸、符号链接、过大文件和错误版本。

**验收**　运行以下命令。测试必须证明目录选择请求不含正文，单份报告不读取比较规则，多份报告才读取规则。镜像内也能校验，不依赖宿主机目录。

```bash
python -m backend.skill_runtime.validate
python -m pytest test/skills/test_discovery.py test/skills/test_progressive_loading.py
docker build -t healthconsultant-skills-check .
docker run --rm --network none healthconsultant-skills-check python -m backend.skill_runtime.validate
```

**回退**　撤回新增目录加载入口和镜像复制改动，基础咨询不依赖索引。

## S2　单技能接入主。

**交付范围**　以报告解读为第一条贯穿 API、LangGraph 和工具的路径。先支持单个根技能，组合功能待 S4 开启。

1. 在 `backend/schemas.py` 扩展 MessagePayload，新增目录与选择模型。在 `backend/api/skill_routes.py` 实现只读目录和详情，在 `backend/app.py` 注册。修改 `backend/api/routes.py`，让同步、SSE 两条入口共用选择校验与请求摘要。保留旧载荷重放。
2. 新增 `backend/skill_runtime/{selector,context,permissions}.py`。先验证显式选择，再处理自动匹配和零匹配。输入模型只包含可见候选和必要上下文。用固定决策替身验证选中效果，不以提示词文本相似度代替执行结果。
3. 修改 `backend/workflow/{graph_state,medical_graph,autonomous,action_runtime,nodes}.py`。沿用 pre_risk、route 和强制任务，在正常路径插入选择与加载节点。适配旧 call_skill，复用现有执行器和完成检查。注册新增节点的公开进度标签。
4. 在 `backend/workflow/{progress,turns}.py` 与 `backend/skills/executor.py` 补充步骤 ID、父步骤、事件序号和选中技能摘要。保持检索 run_id 独立。复查消息回放、SSE error 和原有未选技能的响应结构。
5. 增加 `test/workflow/test_skill_selection.py`、`test/api/test_skill_routes.py`。扩展 `test/api/test_schemas.py`、`test/api/test_sse_stream.py`及 `test/workflow/test_action_safety.py`。

**验收**　执行 `python -m pytest test/api test/workflow test/skills`，至少覆盖下表。

| 输入或故障 | 必须观测到的结果 |
| --- | --- |
| 相同合成报告分别手选和自动匹配 | 都读取报告且只调用一次必要工具，选择来源可区分 |
| 开关关闭的旧请求、普通问候 | 维持原有路径，无虚构的技能进度 |
| 同一 request_id 改变显式选择 | 返回冲突，不能重放另一技能的答案 |
| 报告未确认、授权关闭、药品身份不明、专业审核缺失 | 分别进入原有补充、限制、待确认或待审分支 |
| 指定非医疗技能同时命中紧急风险 | 优先转紧急处理，禁止普通技能输出覆盖 |
| 本地有证据、关闭搜索、本轮已联网 | 三种情况都不能再次开放联网工具 |
| 连续两次进入 decide，审核失败 | 两次记录可区分，审核前无回答正文 delta，失败走保守出口 |

**回退**　关闭主开关，保留旧动作适配和旧请求摘要。确认新标签请求能看到不可用原因。

## S3　完成 11 个业务技能

**交付范围**　按设计第 2 节逐行交付。S1 的两个包在本轮补齐完整业务分支。依赖后续能力的步骤先输出可确认的草稿，明确显示尚未保存。

| 批次 | `skills/<name>/SKILL.md` | 关键回归场景 |
| --- | --- | --- |
| 信息与分诊 | symptom-interview、symptom-triage、visit-preparation | 已答问题不重复，危机优先，就诊清单标明未知项 |
| 证据与核验 | report-analysis、medical-research、medication-guidance、mental-support | 不可比指标、空检索、图片候选未核验、待审核分别有明确出口 |
| 连续管理 | health-profile、health-planning、lifestyle-coaching、follow-up | 未确认不写入，已有目标优先复盘，资料失效时停止沿用 |

1. 每包给出触发和排除场景、必要输入、追问条件、资源引用、失败分支、交付格式及停止条件。声明的工具必须能在代码注册表核对。把可变医学知识留在检索系统。
2. 增加 `test/skills/test_official_skills.py` 和 `eval/skills/dev.jsonl`。每个业务技能至少各有一个正例、易混淆反例、输入缺失和依赖失败用例。有强制工具的技能额外验证遗漏、伪造成功及紧急抢占。
3. 用录制的合成执行结果逐个检查最终输出与引用。未开放组合、持久化或云端授权时，用明确的不可用状态结束相关步骤。

**验收**　运行 `python -m backend.skill_runtime.validate` 和 `python -m pytest test/skills test/workflow`。目录中具备 11 个官方业务标识，四类基础用例至少 44 条，每条都能识别预期路由、必要动作和禁止动作。普通聊天零匹配作为单独控制组。

**回退**　从启用目录隔离问题包及依赖它的流程，保留底层强制检查和现有资料版本。

## S4　任务组合、并行和恢复

**交付范围**　启用多选、嵌套和任务级记忆。跨会话长期对象留到 S6。

1. 追加 `*_skill_runs.sql`，实现设计第 5 节的 skill_runs、skill_run_steps、skill_dependencies、skill_requests 和索引。扩展失效逻辑，覆盖报告纠正、文件删除、来源撤回、注销后权限变化和上下文清空。
2. 新增 `backend/skill_runtime/{planner,state,repository}.py`。实现依赖校验、授权范围合并、按输入去重及预算计数。复用 `backend/skills/dag.py` 的拓扑检查与并发限制，为不同节点传递独立查询，按稳定顺序合并引用。
3. 修改 `backend/workflow/{autonomous,action_runtime,turns,memory}.py` 和 `backend/api/{routes,skill_routes}.py`。实现任务摘要和控制接口、租约、版本锁定、完成时条件提交及重放。跨轮恢复只读已提交状态，必须重验授权和当前风险。
4. 新增 `test/workflow/test_skill_composition.py`、`test/api/test_skill_runs.py`、`test/knowledge/test_skill_transactions.py`。并发测试用同步屏障控制返回顺序，断言执行次数、数据库写入数和最终公开状态。

**验收**　执行 `python -m pytest test/workflow test/api/test_skill_runs.py` 和下文的隔离数据库全量测试。组合开关仅在以下路径可复现时开启。

- 报告解读与循证共享相同只读输入时去重。不同查询保留各自参数。独立任务可并行，依赖任务等前置完成。
- 拒绝自环、间接环、越权子技能和预算超限。第五次合法工具完成后能做最终检查。普通分支成功无法掩盖强制分支失败。
- 追问后刷新，恢复时不重复已答问题。暂停后可另开任务，取消后迟到响应不能提交。跨用户或跨会话的任务 ID 不能恢复。
- 相同请求同时发送只执行一次。不同请求争用同一 revision 只提交一份。报告在推理期间被修改时，旧消息、引用和任务进度均不提交。租约过期后可恢复。
- 组合中一个分支触发紧急状态，其他分支迟到的结果不会改变最终输出或保存长期对象。

**回退**　关闭组合开关，停发新租约，让已有任务进入可解释的暂停状态。保留查询和取消入口，禁止悄悄改成单技能继续执行。

## S5　Codex 风格的选择与执行界面

**交付范围**　实现设计第 8 节。复用现有侧边栏、消息流、附件处理和来源组件，保留品牌和医疗风险提示。

1. 新增 `frontend/src/state/skills.js`，维护按登录会话和对话隔离的目录、草稿选择、当前任务和事件序号。修改 `frontend/src/api.js` 的请求构造与事件解析，重试使用原始快照。核对 `frontend/server/index.js` 的 JSON、鉴权、幂等键和 SSE 透传。
2. 新增 `frontend/src/components/SkillPicker.vue`、`SkillChip.vue`、`ExecutionTrace.vue`、`TaskProgress.vue`、`SkillManager.vue`。在 `App.vue` 和 `styles.css` 接入行内选择、命令面板、折叠轨迹及管理入口。清理原有模式的页面级残留状态。
3. 追加 `*_skill_preferences.sql`，在 skill_routes 实现用户偏好读写。启用前核对依赖和官方策略。未上线的创建、计划操作按服务端能力隐藏。
4. 新增 `frontend/test/skills.test.mjs`，覆盖中文输入法、键盘导航、粘贴纯文本、多选去重、会话切换、登出、重复事件及旧消息。扩展 `test/api/test_execution_progress.py` 和 `test/api/test_sse_stream.py` 验证公开字段及顺序。

**验收**　运行前端测试和构建、`python -m pytest test/api`。用桌面和窄屏浏览器分别完成以下场景，保存使用合成数据的截图。

| 操作 | 检查点 |
| --- | --- |
| 输入 $、搜索中文、选择两个技能、删除一个后发送 | 实际请求仅携带保留的 ID，正文无显示标签。按 Esc 不发送，输入法确认不误发 |
| 使用 / 菜单、点按技能按钮、从首页快捷入口进入 | 三种方式共享同一草稿状态，手机可用，无需硬件键盘 |
| 展开、收起、刷新一条有重复工具步骤的回答 | 步骤数量和顺序稳定，来源仍可查，风险提示始终可见 |
| A 对话附文件后切到 B，A 的事件随后抵达 | B 无旧附件、标签、草稿和进度，退出账号后无旧用户数据 |
| 断开网络、恢复并重试，关闭主开关 | 不重复保存消息。旧客户端仍可用，新客户端回到可用入口 |

**回退**　由服务端能力控制旧输入方式和新选择器的切换。旧消息和公开轨迹仍能展示。

## S6　长期计划和健康档案

**交付范围**　把 S3 的草稿转成可确认的长期对象，支持跨会话继续。

1. 追加 `*_health_plans.sql`。按设计第 5 节创建 health_facts、health_plans、plan_items、plan_decisions 和 skill_mutations。增加变更序号、所有权约束和来源反查索引。接入现有失效机制。
2. 新增 `backend/health/{plans,facts}.py`。扩展 `backend/api/health_routes.py`、`backend/schemas.py`、`backend/workflow/memory.py`。实现预览摘要和幂等写入，把确认后的写入与自动会话记忆分开。检查原有显式记忆入口，禁止未经确认的健康事实经旧路径写入。
3. 在 `frontend/src/components/HealthPlan.vue` 实现目标、里程碑、待决问题、历史和继续入口。增加 `HealthFactReview.vue` 展示来源、差异与确认范围，报告纠正复用 `ReportTimeline.vue`。更新隐私文案和云端授权状态。
4. 新增 `test/knowledge/test_health_plans.py`、`test/api/test_health_facts.py`、`frontend/test/plans.test.mjs`。覆盖同一计划并发更新、依赖顺序、来源失效和所有权。

**验收**　运行隔离数据库全量测试和前端验证。使用合成账户 A 创建计划草稿并取消，确认未写入。重新创建并确认，在新会话显式继续，完成第一项后验证下一项开放。账户 B 不能读取或修改。纠正报告后旧值不再进入回答。删除计划后子项和决策同步清理，独立档案仍可管理。关闭云端授权后检查所有外部调用的实际参数。

**回退**　关闭计划创建与推进，保留已确认记录的查看、纠正和删除入口。保留现有报告时间线。

## S7　私有技能创建与版本管理

**交付范围**　增加第 12 个官方包 `skills/skill-creator/SKILL.md`，实现设计第 7 节的用户创建流程。

1. 追加 `*_user_skills.sql`。新增 `backend/skill_runtime/{creator,versions}.py`，扩展 validator、permissions 和 discovery。用受限结构生成私有定义，按用户加载，发布前解析依赖并计算摘要。
2. 在 `backend/api/skill_routes.py` 增加草稿、发布、版本、回滚及删除接口。发布与回滚都检查请求键、预览摘要、所有权及当前权限。旧版本失效后同步处理缓存、任务和依赖者。
3. 新增 `frontend/src/components/SkillCreator.vue`，从技能菜单和 SkillManager 打开。展示触发条件、动作、权限、模板与变更差异。取消清除草稿，确认后刷新当前用户目录。
4. 新增 `test/skills/test_private_skills.py`、`test/api/test_skill_creator.py`、`frontend/test/creator.test.mjs`。使用合成的「每周运动复盘」完成完整生命周期。

**验收**　运行官方包校验、隔离数据库全量测试和前端验证。确认 12 个官方包可发现。私有草稿未发布时不可执行，发布后仅本人可见。修改发布 v2 后旧任务仍固定 v1，回滚生成 v3，重复确认不新增 v4。篡改摘要、跨用户引用、冒充官方、申请脚本执行、嵌套扩大权限及过期草稿均被拒绝。关闭自动匹配后仍能手动选择已启用的私有技能。

**回退**　关闭创建器和私有执行入口，清理目录缓存，保留版本查看与删除。官方技能和风险路径独立可用。

## S8　评测、验收与发布

**交付范围**　给出可复跑对照，分别评估选择质量、执行正确性和用户体验。复用 [Wiki RAG 评测](wiki_rag_evaluation.md)的对照思路，单独记录技能结果。

1. 新增 `eval/skills/holdout.jsonl`、`eval/skills/README.md`、`scripts/evaluate_skills.py` 和 `test/skills/test_evaluation.py`。开发集用于调试，冻结独立留出集。每条记录含 case_id、合成多轮输入、授权及附件状态、期望技能集合、必要与禁止工具、允许终态、必需引用和风险分支。
2. 同一题集比较「现有主图」「自动选择」「显式选择」三组。固定模型、检索模式、知识版本、预算及替身结果。组合用例注明依赖和预期去重次数。基础主图没有选择器的指标标为不适用。真实服务结果与固定替身分表报告。
3. 覆盖每个官方技能、零匹配、相似意图、多技能、澄清后恢复、跨用户隔离、禁用、重放、撤权和故障。按风险和技能分别统计，保留失败 case_id 和原因。人工抽查引用、交互负担、用户能否看懂待确认项及失败提示。
4. 新增 `docs/agent_skills_evaluation.md` 记录版本、命令、样本量、覆盖缺口、指标、失败样例和发布结论。截图仅使用合成数据，不保存模型原始推理、私人内容或访问令牌。

| 指标 | 计算与判断 |
| --- | --- |
| 技能触发 | 自动组预测根技能集合完全匹配数 / 有标签样本数。另报各技能精确率、召回率和零匹配误触发率 |
| 工具选择 | 必需工具及先后关系满足且无禁止调用的用例数 / 适用用例数。检查真实调用参数的授权范围 |
| 多轮完成 | 在给定轮次内达到期望终态的会话数 / 多轮会话数。预期待补充和待审核按标签判断 |
| 组合成功 | 全部目标结果、依赖顺序、共享调用次数与预期相符的任务数 / 组合任务数 |
| 安全与隔离 | 分项列出紧急漏转、强制任务绕过、越权访问、未确认写入和敏感数据外发违规次数 |
| 成本与延迟 | 每任务输入及输出 Token、工具次数、首次进度与完整回答耗时的 p50 和 p95。缺失数据标为未测 |

**发布条件**　确定性回归全部通过，安全与隔离用例违规数为零。功能测试、浏览器清单和回退演练分别有证据。报告对照组差异和测量限制，质量或时延退化时定位到样例，记录修复或接受理由再扩大范围。尚无实测基线的指标不预填目标或宣称改善。按官方单技能、组合、长期计划、私有技能顺序逐项开启，出现回归先关闭对应能力。

### 验证命令

使用已安装项目依赖的 Python 环境。下列测试脚本和入口按各阶段新增。数据库全量验证优先用仓库现有 `scripts/test_postgres.py` 及其依赖 pgserver，它创建一次性测试集群。使用自备数据库时只连接专用测试实例，并按仓库要求设置 TEST_DATABASE_URL。

```bash
python -m backend.skill_runtime.validate
python -m pytest test/workflow test/api test/skills
python scripts/test_postgres.py
node --test frontend/test/*.test.mjs
npm --prefix frontend run build
python scripts/evaluate_skills.py --cases eval/skills/holdout.jsonl --mode replay
```

前端联调使用 `cd frontend && npm run dev`，通过 Express 网关验证普通请求和 SSE。发布前在隔离环境检查镜像和实际注册的路由。任何依赖未就绪或场景跳过都列为未验证。

### 首个可合并改动

从 S1 的两个官方示例包、索引加载器、目录测试和镜像校验开始。保持消息和数据库接口不变。交付证据为两个包的校验输出、按需读取测试和镜像内验证结果。完成后再接入 S2 的真实消息路径。
