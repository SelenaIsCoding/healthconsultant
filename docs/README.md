# 小脉开发文档

[项目首页](../README.md) · [开发指南](development.md) · [领域术语](agents/domain.md)

## 按任务查找

| 模块 | 设计和实现计划 | 评测或资料 |
|---|---|---|
| 咨询工作流 | [执行与审核](agent_harness_design.md) · [迭代](harness_iteration_plan.md) | [工程计划](code_iteration_plan.md) |
| 技能 | [技能包与工具](agent_skills_design.md) · [迭代](agent_skills_iteration_plan.md) | [离线验收](agent_skills_evaluation.md) |
| 知识检索 | [RAG](rag.md) · [Wiki 迭代](wiki_v2_iteration_plan.md) | [检索对照实验](wiki_rag_evaluation.md) · [来源与授权](health_sources_research.md) |
| 记忆 | [记忆设计](memory_design.md) · [迭代](harness_iteration_plan.md) | [评测协议](memory_evaluation.md) |
| 药品识别 | [设计](pill_recognition_design.md) · [迭代](pill_recognition_iteration_plan.md) | [药品工具测试](../test/skills/) |
| 隐私 | [设计](privacy_design.md) · [迭代](privacy_iteration_plan.md) | [附件生命周期](../backend/attachments/) |
| 后训练 | [设计](post_training_design.md) · [迭代](post_training_iteration_plan.md) | [实验](post_training_experiments.md) |

设计和计划可能包含尚未实现的功能。核对运行行为时，请同时查看对应代码和评测记录。

## 历史资料

- [早期架构审查](archive/architecture_review.md) · [图示版](archive/architecture_review.html)
- [Wiki 调研](archive/llm_wiki_research.md) · [初版实施方案](archive/wiki_rag_implementation_plan.md)
- [初始测试基线](archive/iteration_test_results.md) · [第一轮实现与验证](archive/i1_implementation_results.md)

仓库协作约定见[根目录指南](../AGENTS.md)和[本地任务管理说明](agents/issue-tracker.md)。
