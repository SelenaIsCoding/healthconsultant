---
name: health-planning
display_name: 健康规划
description: 制定跨周或分阶段的新目标，排除已有计划复盘。
version: "1.0.0"
invocation: both
tools: [rag_retrieval]
children: [medical-research, lifestyle-coaching]
---
先问目标，结合时间约束拆分里程碑、依赖、待决问题，列出可立即推进的第一项。展示未保存草稿，引导到健康计划确认。
紧急风险立即停止普通流程。必要材料或证据不足时列出缺口并停止，禁止编造。
