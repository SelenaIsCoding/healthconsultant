# 当前项目架构审查与深化建议

日期：2026-12-12。审查对象：当前工作区，而非仅 HEAD。状态：静态审查，未实施重构、未运行服务或回归测试。

## 结论

优先深化行动执行与安全完成条件，其次处理附件生命周期和检索运行。当前主要摩擦是同一业务规则分散在调用方、隐含状态顺序较多；不是缺少目录或设计模式。先集中规则再扩展 Wiki，可避免把新的声明、版本与审核机制接入重复执行路径。

## 范围与依据

- 查看近 25 条提交及路径定向历史。最近相关提交主要涉及 frontend；当前 backend/ 与 docs/ 尚未跟踪，frontend 核心文件也有工作区修改，因此提交频次不能代表当前后端热点。审查同时覆盖当前运行路径和即将接入 Wiki 的模块。
- 检查根 AGENTS.md 与 docs/AGENTS.md。后者包含旧 consultant/src 路径，本文以当前 backend 与真实导入关系为准。
- 未发现 GLOSSARY.md 或 docs/adr/。沿用现有“报告、指标、附件、会话、技能、证据、知识库”业务名称；本轮不创建尚未确认的新领域词汇或 ADR。
- 读取 HTTP 入口、workflow、技能执行、RAG、持久化、文件存储、Vue 状态和相关测试；另由独立新上下文审查者交叉核对 workflow/RAG/持久化。
- 不读取 .env、私有上传或患者数据。结论不包含 provider 实测、数据库并发复现或医疗质量评测。

## 当前运行地图

```mermaid
flowchart LR
    V[Vue App.vue] --> N[Express 代理]
    N --> R[routes.py]
    R --> G[medical_graph]
    G --> D[autonomous 决策与执行]
    D --> S[SkillExecutor / 技能]
    S --> K[RAGPipeline / pgvector]
    S --> F[报告 / 药品 / 心理 / 网络]
    D --> E[证据 / 风险 / 回答复核]
    G --> M[状态压缩与 db_utils]
    R --> U[附件存储与 OCR]
```

当前正常图路径走 route → decide，不是 plan → skills。graph_nodes.py 包含遗留编排，但仍有活跃导入，不应整文件删除。重排器与 LightRAG 接线存在，不等于当前已启用。

## 判断标准

- **module / interface / depth**：调用方需知道的事实越少，能完成的行为越完整，depth 越高；代码行数不衡量 depth。
- **seam / adapter**：seam 是能替换行为的位置，adapter 是在此满足 interface 的具体实现；一个 adapter 只说明假设中的变化，不应立即生成框架。
- **locality / leverage**：规则与验证集中在一处是 locality；调用方学到更少但得到更多行为是 leverage。
- **deletion test**：删除后复杂性消失，说明可能只是透传；删除后复杂性散落多个调用方，说明 module 有价值。对每个候选检查深化是否真正集中规则。
- **the interface is the test surface**：调用方和测试跨相同 seam。本轮给出深化方向，不提前设计方法列表、参数或最终 interface，待选中后讨论。

## 1. 收拢行动执行与安全完成条件

**Strong · P0 · in-process**

涉及文件：[backend/workflow/autonomous.py:91](../../backend/workflow/autonomous.py)、[backend/workflow/nodes.py:69](../../backend/workflow/nodes.py)、[backend/workflow/medical_graph.py:159](../../backend/workflow/medical_graph.py)、[backend/skills/executor.py:30](../../backend/skills/executor.py)。

**问题：** 强制技能的完成条件、实际输入、结果判断和注册分散在多个 module，调用方必须掌握跨文件顺序。

**证据与限制：** autonomous.py:98 的 completed 只读取行动记录中的 skill 名称；nodes.py:75–77 跳过失败结果。若强制技能失败后另一次 RAG 成功，再请求 answer，当前检查可能把“执行过”当作“成功完成”。这是静态发现，尚未复现完整回答路径；后续证据与模型复核不应被当作该条件的确定性替代。

**深化方向：** 深化行动执行 module，把强制技能成功条件、安全技能原始输入、技能资格和失败去向放在同一处；决策模型提出行动，确定性规则决定能否完成。

**seam：** seam 放在行动执行与完成判定处；先使用现有 SkillExecutor、SkillResult，保留已有 timeout/retry 行为，不新增通用调度框架。

**adapter：** 现有 report_reader、medicine_reader、mental_support 是真实的不同技能 adapter，值得复用注册机制；不为只有单一实现的每个规则创建 adapter。

**depth 与删除检验：** deletion test：删除重复注册与单任务 DAG 搭建后，若调用方仍需维护 required 映射、输入重写和成功状态，复杂性只是移动；只有这些知识集中到 module 内才增加 depth。

**收益：** locality：安全规则集中；leverage：两条路径共享判断；interface：测试真实行动结果。

**测试：** 通过当前工作流可达入口验证“强制技能失败 + RAG 成功 + answer”、身份未确认、专业审核待定、超预算和输入改写。现有 test/workflow/test_autonomous.py 覆盖预算、重复调用、非法工具及空证据，不能代替上述路径。

**补充判断：** 当前图 route → decide，plan/skills 虽注册但没有正常可达入边。graph_nodes.py 仍提供 update_memory 和其他活跃辅助函数，不能整文件删除。先迁出活跃记忆职责，再移除确认为遗留的编排；最小 DAG 测试不等于当前入口的端到端测试。

```text
Before                                  After
决策：可用技能与 required
执行：注册 / 输入重写 / 单任务 DAG
分支：成功判断与风险结果
                                        行动执行 module → 内部：技能执行 + 强制条件 + 失败去向 → 决策与分支消费同一事实
```

## 2. 深化附件生命周期 module

**Strong · P1 · local-substitutable**

涉及文件：[backend/api/routes.py:530](../../backend/api/routes.py)、[backend/api/routes.py:675](../../backend/api/routes.py)、[backend/api/routes.py:707](../../backend/api/routes.py)、[backend/db_utils/db_utils.py:542](../../backend/db_utils/db_utils.py)、[backend/storage/minio.py:1](../../backend/storage/minio.py)。

**问题：** 上传调用方同时掌握去重、配额、对象写入、记录创建、OCR、确认与补偿，interface 的隐含约束过多。

**证据与限制：** routes.py:530–661 实现完整上传过程：先查已有文件再做应用侧去重；put_object 成功后 db_create_file 位于后续 OCR try 之外，记录创建失败时当前路径没有对象补偿。删除先删数据库记录再调用 delete_object；需要核查存储失败时的重试语义，不能假设已具备跨资源一致性。

**深化方向：** 深化附件生命周期 module，由其拥有上传、确认、重试、删除的状态转换和补偿；HTTP 调用方只做身份与输入输出适配，复用现有 file_service 的解析实现。

**seam：** seam 放在完整附件操作处，数据库与对象存储事务差异留在 implementation 内；后台任务可后续接入，不以本次重构直接承诺持久队列。

**adapter：** MinIO 是真实对象存储 adapter；测试中使用行为替身模拟上传/删除失败。没有第二种真实部署需求时，不提前扩展多云 adapter 工厂。

**depth 与删除检验：** deletion test：移除路由中的状态分支后，若相同补偿逻辑在重试、确认或未来知识上传调用方重复出现，module 仍 shallow；让状态规则集中才能产生 depth。

**收益：** locality：补偿集中；leverage：确认和重试复用；interface：失败注入有落点。

**测试：** 保留 test/api/test_file_upload_idempotency.py、test/api/test_auth_isolation.py 等传输与隔离测试；新增通过附件 interface 验证对象成功/记录失败、OCR 失败重试、并发相同上传及删除失败恢复。数据库唯一性和事务行为另用 PostgreSQL 集成验证。

**补充判断：** Wiki 实施方案中的来源上传也有相似生命周期，但个人报告与医学素材的发布语义不同。共享已验证的存储/任务 implementation，避免用一个泛型文档 module 抹平两者差异。

```text
Before                                  After
上传路由：配额 → 去重 → 存储 → OCR
确认路由：解析与状态更新
删除路由：数据库 → 存储
                                        附件生命周期 module → 内部：状态转换 / 幂等 / 补偿 → 上传、确认、删除共享规则
```

## 3. 深化检索运行 module

**Strong · P1 · in-process**

涉及文件：[backend/rag/utils.py:435](../../backend/rag/utils.py)、[backend/rag/utils.py:499](../../backend/rag/utils.py)、[backend/rag/utils.py:591](../../backend/rag/utils.py)、[backend/rag/store.py:143](../../backend/rag/store.py)、[backend/workflow/medical_graph.py:55](../../backend/workflow/medical_graph.py)。

**问题：** 检索调用者隐式承担首次建表/导入的耗时，而检索成功还依赖同步日志提交成功。

**证据与限制：** create_rag_pipeline 在 utils.py:596–611 建库表、确保知识库，并在 RAG_AUTO_INGEST 默认 true 时按条件导入。RAGPipeline.run 将召回放在线程中，但 :499–514 的重排与日志仍同步执行；store.log_retrieval 的事务异常会向外传播，使 executor 可能重试整次检索。当前生产初始化 reranker=None，重排阻塞是启用后的风险。

**深化方向：** 深化检索运行 module，将离线导入从在线构造中移出，明确日志提交失败的业务策略，并在 module 内安排阻塞工作、候选融合和运行记录。

**seam：** 沿用现有 run 与 PipelineResult 的 seam；先减少调用方必须知道的初始化和异常规则，不为 Wiki 再叠加一套平行检索框架。

**adapter：** PgVectorStore 是当前真实存储 adapter；LightRAGClient 只是可选接线，不代表已有第二个线上 adapter。未来 Wiki 模式可复用候选处理 implementation，无需立即为每一步定义通用 interface。

**depth 与删除检验：** deletion test：删除兼容参数和构造副作用应直接消除调用方知识；若仅把 utils.py 切成多个同等宽的 module，depth 不会增加。

**收益：** locality：运行策略集中；leverage：Wiki 复用检索；interface：成功与失败可测。

**测试：** 现有 test/rag/test_hybrid_search.py 主要验证融合。增加通过检索 interface 的日志失败、首次运行不导入、空召回、provider 超时和响应性测试；若日志必须可靠则返回明确失败并避免重复昂贵调用，若允许降级则显式记录 degraded，不能无条件吞错。

**补充判断：** 向量与关键词目前顺序 await；是否并发属于测量后优化。先确定失败语义与初始化职责，再用固定基线评估性能，避免把代码拆分当作检索质量提升。

```text
Before                                  After
构造：初始化数据库 + 可能导入
run：查询 / 融合 / 同步重排
run：同步日志事务
                                        检索运行 module → 内部：候选处理 + 阻塞安排 + 结果语义 → 离线导入独立执行
```

## 4. 深化会话状态 module

**Worth exploring · P2 · local-substitutable**

涉及文件：[backend/workflow/medical_graph.py:207](../../backend/workflow/medical_graph.py)、[backend/workflow/medical_graph.py:235](../../backend/workflow/medical_graph.py)、[backend/db_utils/db_utils.py:1218](../../backend/db_utils/db_utils.py)、[backend/db_utils/db_utils.py:1250](../../backend/db_utils/db_utils.py)、[backend/api/routes.py:305](../../backend/api/routes.py)。

**问题：** 会话状态的读取、压缩 metadata、保留/清空与保存由 workflow 和持久化 module 共同解释，缺少明确的同会话并发语义。

**证据与限制：** prepare_api_graph_state 先 load，再构造压缩上下文，随后单独保存 metadata；save_api_agent_state 在结束时再保存历史等字段。db_save_agent_state 内部还会读取旧状态并按 None 合并。当前请求入口没有显式每会话串行化或版本冲突处理，存在重叠请求覆盖的风险，尚未做并发复现。

**深化方向：** 深化会话状态 module，让状态保留、清空、压缩版本与并发冲突策略由一处拥有；将数据库往返集中，但不要跨 LLM 调用持有长事务。

**seam：** seam 放在一次会话状态变化处；采用版本检查还是请求串行化留待选中候选后决定。不能在此直接假设使用进程锁能覆盖多 worker。

**adapter：** PostgreSQL 是当前持久化 adapter；并发与提交必须用数据库集成测试验证，内存 adapter 只能验证合并行为，不能证明真实锁语义。

**depth 与删除检验：** deletion test：workflow 若仍需了解 None 保留、空集合清空和多次写入顺序，module 仍 shallow。把这些规则集中后，小 interface 才有 depth。

**收益：** locality：状态语义集中；leverage：多入口复用；interface：并发行为明确。

**测试：** 保留 test/api/test_memory_connection.py 和隔离测试；增加同会话重叠请求、不同会话互不阻塞、清空与 None 保留、失败后状态一致性。LLM 等待不占数据库锁或长事务。

**补充判断：** db_utils.py 较大本身不构成拆分理由；先围绕会话状态这一真实规则集合深化，不先为 users/messages/memories 批量建立薄 repository。

```text
Before                                  After
workflow：读旧状态
workflow：压缩 + 保存 metadata
持久化：再读 → 合并 → 保存
                                        会话状态 module → 内部：保留 / 清空 / 冲突处理 → workflow 不解释持久化细节
```

## 5. 深化前端会话与附件状态 module

**Worth exploring · P2 · in-process**

涉及文件：[frontend/src/App.vue:145](../../frontend/src/App.vue)、[frontend/src/App.vue:243](../../frontend/src/App.vue)、[frontend/src/App.vue:265](../../frontend/src/App.vue)、[frontend/src/App.vue:298](../../frontend/src/App.vue)、[frontend/test/auth.test.mjs:26](../../frontend/test/auth.test.mjs)。

**问题：** App.vue 同时拥有身份、会话选择、流式消息、上传重试及预览状态；测试需截取 script 文本执行才能触达行为。

**证据与限制：** auth.test.mjs:26 起拆分 <script setup>、删除 import，并用 vm 模拟 Vue primitives。App.vue 的 loadMessages 和流事件回调直接覆盖共享 messages；切换会话、退出登录和旧请求返回的组合行为需回归验证。此处仅报告状态所有权风险，未证明已出现跨用户显示。

**深化方向：** 深化前端会话状态与附件状态 module，使请求归属、取消/忽略过期响应、退出清理和流事件归并各自在同一处，App.vue 保留视图组合。

**seam：** seam 放在可直接 import 的状态行为处；不要只抽出按钮或把全部 ref 原样暴露成宽 interface，也不因文件变长就引入全局状态框架。

**adapter：** 现有 frontend/src/api.js 是网络 adapter；测试用可控延迟的 adapter 模拟流和上传，与真实客户端共用相同行为语义。

**depth 与删除检验：** deletion test：若删去提取后的 module 只会让全部 ref 和协调逻辑回到 App.vue，说明只是搬家；只有隐藏请求归属与事件归并 implementation 才增加 depth。

**收益：** locality：过期响应处理集中；leverage：新页面复用状态；interface：无需源码切片。

**测试：** 保留身份过期与请求超时断言，逐步用正常 import 替换源码切片。增加 A 请求未完成切到 B、登出后旧响应返回、流中断后重试、附件确认状态恢复；至少保留真实 Vue 交互验证，避免只测伪造 ref。

**补充判断：** 不建议此刻删除 Express：当前确有代理与生产静态文件职责，84 行规模不是主要摩擦。是否保留双层部署需要真实部署需求，本轮不为它发明新抽象。

```text
Before                                  After
App.vue：身份 + 会话 + 流 + 附件
测试：切片源码 → 删除 import
vm：模拟 Vue primitives
                                        会话状态 / 附件状态 module → 内部：请求归属 + 事件归并 → 视图与测试跨同一 seam
```

## 与 Wiki 实施方案的关系

[Wiki 实施方案](wiki_rag_implementation_plan.md)是目标设计，不是已实现事实，也不是 ADR。本报告针对当前代码。推进目标设计时应作以下调整：

1. 首先解决候选 1 的强制完成条件，再让新的档案读取和 Wiki 检索进入行动循环，避免增加新的重复判断。
2. 候选 2、3 与 Wiki 的来源版本和检索运行建设合并推进，避免先做一次重构，再另建一套相同职责。
3. 为会话中的档案版本、引用与删除传播补上候选 4 的状态语义，再承诺可复现回答。
4. Wiki 前端页面接入候选 5 的状态 module；不要同时引入全局状态框架、图数据库和第二套检索框架。

## 推荐顺序与验收

| 顺序 | 候选 | 本轮之后的最小验证 |
| --- | --- | --- |
| 1 | 行动执行与安全完成 | 当前可达图中强制技能失败不能被普通 RAG 成功掩盖 |
| 2 | 附件生命周期 | 外部存储/数据库任一失败均有明确状态和可重试恢复 |
| 3 | 检索运行 | 首次请求不隐式导入；日志失败有明确业务语义 |
| 4 | 会话状态 | 同会话重叠请求与清空/保留规则确定且可测试 |
| 5 | 前端状态 | 无源码切片；旧响应不覆盖新会话或退出状态 |

各项重构先补真实行为回归，再替换内部 implementation；保持必要的传输、权限、数据库集成与视图测试，不因“深 module”删除不同职责的验证。测试数量减少不是验收目标，跨文件规则重复减少才是。

首选候选 1：它直接关系健康咨询完成条件，也是 Wiki 扩展将经过的现有路径。先复现静态风险，明确失败、重试和停止策略，再收拢规则。若未复现，仍记录阻断它的确定性条件，避免以模型输出偶然安全作为结论。

## 本轮产物与未做事项

同时提供 [可视化 HTML 报告](architecture_review.html)。本轮仅保存审查文件；未修改实现、未运行回归测试、未替用户选择最终 interface。下一步由用户选择候选，再讨论约束和 module 的具体形态。
