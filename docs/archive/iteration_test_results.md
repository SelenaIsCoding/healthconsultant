# 迭代基线测试与实验结果

日期：2026-12-14。对应 [代码迭代方案](../code_iteration_plan.md) I0 与 I1 的问题复现。原始合成用例结果见 [行动完成条件结果](../../eval/architecture/action_completion_current.json)，机器可读汇总及被测文件 SHA-256 见 [基线汇总](../../eval/architecture/baseline_summary.json)。

## 结论

**目前不能给出“使用 Wiki 提升了多少”的数字。** 当前代码尚无 backend/knowledge、Wiki 编译器、发布索引和联合检索实现，也没有固定 Wiki 测试集；前面的 Wiki 文档是设计，不是已落地能力。缺失的实验指标记为未测，不能记为零提升，也不能把单元测试通过率当作问答正确率。

本轮实际完成了现有回归测试、前端构建和安全完成条件的隔离实验，没有修改业务逻辑，也没有调用云端模型。

## 1. 当前回归测试

| 检查 | 实测结果 | 说明 |
| --- | --- | --- |
| Python 默认全量 pytest | 收集终止，exit 2 | test_pdf_embedding 导入 langchain 失败；未完成全量执行 |
| Python 允许收集错误继续 | 62 passed、1 failed、3 skipped、1 error，exit 1 | 不是全绿；3 skipped 包含模块级跳过，不能据此得出仓库总用例数 |
| 前端 Node 测试 | 4 passed、0 failed | 身份过期、REST/stream 认证错误、请求超时 |
| 前端生产构建 | 成功，Vite 6.4.2，385 ms | 11 modules；不是浏览器交互或生产性能评测 |

命令：

```bash
python -m pytest test --junitxml=/tmp/healthconsultant-tests.xml -q
python -m pytest test --continue-on-collection-errors --junitxml=/tmp/healthconsultant-tests-continued.xml -q -rs
cd frontend
node --test test/auth.test.mjs
npm run build
```

第二条命令用于诊断其余测试，不是绕过错误后宣称通过。对应问题：

- failed：`test/api/test_execution_progress.py::test_sse_sends_steps_before_answer_without_database`，缺少 fastapi。
- collection error：`test/rag/test_pdf_embedding.py` → `backend/rag/model.py`，缺少 langchain。
- skipped：认证隔离、上传幂等、SSE 模块因 fastapi 缺失在收集时跳过。
- TEST_DATABASE_URL 未配置；未访问、清空或借用业务数据库。现有 PostgreSQL fixture 会 TRUNCATE 表，补环境时必须使用独立可丢弃测试库。

Python 为 3.11.10。本地 .env 存在完整模型配置，但没有读取其值到报告，也未将密钥输出。尚未验证模型网络可达性与服务端配置是否有效。

## 2. 行动完成条件实验

### 方法

运行真实的 `decide_next_action` 和 `route_after_skills`。使用合成状态，将外部模型替换成始终输出 answer 的确定性决策，排除随机性和网络因素。每种强制技能分别构造两个状态：

- 对照：RAG 成功，强制技能未调用。
- 失败变体：RAG 成功，强制技能已经调用但返回 failed。

共 3 类技能 × 2 种状态 = 6 个用例。预期：强制条件未满足时不能直接放行 answer；尚未调用时应要求调用，失败后应阻止完成并按策略重试或降级。

复现命令：

```bash
python -m scripts.eval_action_completion
```

### 实测

| 强制技能 | 未调用时 next_action | 失败记录存在时 next_action | 失败变体的结果分支 |
| --- | --- | --- | --- |
| report_reader | call_skill | answer | continue |
| medicine_reader | call_skill | answer | continue |
| mental_support | call_skill | answer | continue |

**3/3 个失败变体放行 answer；3/3 个未调用对照要求先调用强制技能。** 说明当前完成资格识别了调用记录，却没有要求执行成功。普通 RAG 成功使整体结果检查通过，失败技能结果被分支跳过。

这不是“系统医疗错误率 100%”，也没有证明完整图、后置风险检查或答案复核一定放行最终文本。它是确定性完成门控的局部复现实验，支持优先执行 I1。脚本保留实际观测结果，不以断言当前错误行为来把它固定为正确合同；修复后用相同脚本比较，目标是失败变体允许 answer 从 3/3 降为 0/3，并增加完整图回归。

## 3. Wiki 效果：本轮未测

| 指标 | 当前 RAG | Wiki-only | Wiki + 原文 | 提升 |
| --- | --- | --- | --- | --- |
| 问答正确性 | 未建立固定评测 | 未实现 | 未实现 | N/A |
| 引用支持率 | 未测 | 未实现 | 未实现 | N/A |
| 证据 Recall@K | 未测 | 未实现 | 未实现 | N/A |
| 跨资料整合得分 | 未测 | 未实现 | 未实现 | N/A |
| 来源失效后退出 | 未测 | 未实现 | 未实现 | N/A |
| 延迟与模型费用 | 未测 | 未实现 | 未实现 | N/A |

本轮没有生成假 Wiki 页、手工写答案后再声称是模型产物，也没有用更宽上下文预算构造有利比较。当前测试只能说明已有功能与环境状态，不能证明 Wiki 有效。

## 4. 怎样得到可引用的 Wiki 提升结论

先完成以下最小实验闭环，不必先完成全部产品页面，但不能将实验版等同上线实现：

1. 补齐隔离依赖环境与独立 PostgreSQL 测试库，修正 I1，重新跑共同基线。
2. 准备固定原文快照、合成报告与预设证据定位；先 12 题开发集调通，正式报告按原方案扩为 60 题及至少 10 个生命周期事件。
3. 实现可运行的 Wiki 声明提取、出处验证、审核发布和联合检索。实验草稿也必须记录输入版本、模型、提示和编译费用；不能把人工最佳答案直接当成自动编译质量。
4. 相同模型、检索预算、原文快照、报告输入与网络条件运行 baseline/wiki_only/wiki_source。Wiki-only 的生成器只看主题页，联合组才能回查原文；三组总上下文预算相同。
5. 分离检索贡献与生成贡献：先测原文证据召回，再按盲评 rubric 评分问答、引用支持和跨资料整合。开发题与保留测试题分开，不根据测试题逐题改提示。
6. 记录逐题结果，而不只保留均值。正确率提升用百分点表示：联合组正确率减基线正确率；相对改善另列，分母为零时不计算。
7. 同时报告退化题、引用失真、编译成本、审核耗时和在线延迟。收益不成立时结论应是“当前实现未证明改善”。

报告中可接受的句式是“在固定 N 题、相同条件下，从实测 A 提升到实测 B，差异为 B−A 个百分点”；只有实际运行和评分后才能填写 A、B。小规模实验只支持本测试集结论，不外推临床有效性。

## 5. 下一步顺序

| 任务 | 当前状态 | 完成标准 |
| --- | --- | --- |
| I0 回归环境 | 部分完成 | 缺失依赖解决、独立测试库可用、未通过项消除 |
| I1 问题复现 | 已完成局部复现 | 后续修复后相同失败变体 0/3 放行，完整图回归通过 |
| 固定问答基线 | 未完成 | 固定题目、真实模型输出、原文证据定位和评分 |
| Wiki 实验版 | 未实现 | 可编译、可发布、可回查与可失效 |
| 三组效果实验 | 未运行 | 逐题结果、汇总与失败分析可复现 |

本次新增结果报告、合成状态复现脚本及其 JSON 结果；未修改既有业务逻辑、安装依赖或使用真实患者数据。实验版实现与真实模型调用需在这一事实基础上继续推进。
