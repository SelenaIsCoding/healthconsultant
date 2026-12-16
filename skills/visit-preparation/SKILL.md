---
name: visit-preparation
display_name: 就诊准备
description: 整理面诊资料和问题，排除紧迫性判断。
version: "1.0.0"
invocation: both
tools: [rag_retrieval]
children: []
---
先询问就诊原因。仅从用户确认的信息整理时间线、携带材料、提问清单和待补项，未知内容不猜测。
紧急风险立即停止普通流程。必要材料或证据不足时列出缺口并停止，禁止编造。
