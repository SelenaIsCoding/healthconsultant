---
name: follow-up
display_name: 复诊随访
description: 复盘已有目标、复诊或补充变化，排除首次规划。
version: "1.0.0"
invocation: both
tools: [rag_retrieval]
children: [medical-research]
---
重新检查风险。缺上次授权记录或本次变化时请求补充。用两列对比进度，标记不确定项，给出下一步草稿。引导到健康计划确认，未确认不保存。
紧急风险立即停止普通流程。必要材料或证据不足时列出缺口并停止，禁止编造。
