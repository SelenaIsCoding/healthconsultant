---
name: symptom-interview
display_name: 症状追问
description: 症状描述不完整，需要逐轮补充，排除单纯查词。
version: "1.0.0"
invocation: both
tools: [rag_retrieval]
children: []
---
先整理已知、未知和纠正项，以最新纠正为准。每轮只问一件未回答的事，不重复追问。资料充足后列出摘要，需要判断就医方向时交由分诊。
紧急风险立即停止普通流程。必要材料或证据不足时列出缺口并停止，禁止编造。
