# I1 首批实现与验证

日期：2026-12-14。范围：行动安全完成条件、实际执行查询记录、LangChain 模型适配导入。不是整个 I1 重构完成，也未实现 Wiki。

## 代码变化

- action_runtime 集中强制技能映射、实际查询和安全结果判定；autonomous 与 nodes 共享该规则。
- 强制技能失败会停止进入回答；成功调用但身份未确认/专业审核未完成仍分流；紧急情况优先于失败和待确认。
- 安全技能使用原始用户输入，重复调用按实际执行查询检查，同时保留 requested_query。
- 新增决定/观察分支的图接线；没有任何结果时仍允许继续决策，区别于执行失败。
- Embeddings 从 langchain_core 导入；智谱 SDK 仅在创建智谱客户端时导入，使用 SiliconFlow 不再因缺少智谱 SDK 而无法导入模型文件。

## 实测结果

| 检查 | 结果 |
| --- | --- |
| 新增行动安全回归 | 15 passed |
| 强制技能失败的隔离实验 | 修复前 3/3 允许 answer；修复后 0/3 |
| 未调用技能的对照 | 修复后仍为 3/3 要求先调用 |
| 全量测试（允许收集错误继续） | 80 passed、5 skipped、1 collection error |
| Python 语法检查与 Black | 通过 |

实验固定模型决策为 answer，只调用真实决策/分支函数，不代表完整图医疗安全率。原始结果分别为 eval/architecture/action_completion_current.json 和 action_completion_after_i1.json，修复前结果保留不覆盖。

复现：

```bash
python -m pytest test/workflow/test_action_safety.py -q
python -m scripts.eval_action_completion
python -m pytest test --continue-on-collection-errors -q -rs
```

全量收集错误来自缺少 langchain_community；额外环境检查还发现 langchain_text_splitters、pypdf、psycopg、pgvector 未安装。5 个跳过来自未配置 TEST_DATABASE_URL。安装 fastapi/langchain 已解决原先对应导入缺失，但不会自动安装所有独立扩展。没有使用业务数据库代替测试库，也没有修改用户 Python 环境。

尚未运行静态类型检查器；compileall 是语法检查，不等同类型检查。遗留编排整理、记忆职责迁移、全部技能注册集中和完整图待确认/紧急分支故障注入仍是 I1 后续工作。Wiki 效果尚未测量，本次数字只说明完成门控修复。

## 图路径补充验证与审查

新增 3 个编译图故障注入场景，分别从实际 input_parse → route → decide 路径验证报告、药品和心理技能失败最终进入 task_failure_answer。输入解析、前置风险、路由模型与记忆持久化使用替身，以隔离云端与数据库；行动决定、完成门控、图分支与失败回答使用真实实现。这是图接线验证，不是完整外部依赖端到端测试。

该测试先暴露 progress.NODE_LABELS 缺少 decide 标签的 KeyError；已补齐 decide、execute_action、observe、answer_review 标签并验证 3 个图场景通过。

### Standards

独立规范审查未发现本轮仓库规则违规。分支字符串跨文件出现是低优先级维护建议，后续可统一类型；不影响本次修复验收。

### Spec

独立需求审查确认失败门控、待确认/审核分流和实际查询记录符合本轮目标。审查提出的完整图验证缺口已补充失败场景；其他 I1 清理仍待完成。

药品强制识别仍沿用现有识别关键词，不代表所有 medication_guidance 都要求身份识别；本轮不扩大业务规则。执行器失败结果目前不携带部分输出，因此紧急优先验证针对成功技能发现紧急情况与其他技能失败并存；若未来支持失败时携带部分风险输出，需要另立合同和回归。
