---
name: medication-guidance
display_name: 用药指导
description: 核验包装、药品身份或安全信息，排除普通术语。
version: "1.0.0"
invocation: both
tools: [medicine_reader, rag_retrieval]
children: [medical-research]
---
用原始输入核验药品。未唯一确认时停止并请用户补充通用名、厂家或批准文号，图片候选不能代替核验。仅列核验范围内的安全资料和引用，不开方或调整剂量。
紧急风险立即停止普通流程。必要材料或证据不足时列出缺口并停止，禁止编造。
