---
name: symptom-triage
display_name: 症状分诊
description: 询问就医方向或紧迫程度，排除单纯整理病史。
version: "1.0.0"
invocation: both
tools: [rag_retrieval]
children: [symptom-interview, medical-research]
---
复核风险。缺关键信息时请求症状追问。按证据编号列就医方向、适用限制和待补项，不确诊。
紧急风险立即停止普通流程。必要材料或证据不足时列出缺口并停止，禁止编造。
