---
name: medical-research
display_name: 医学循证
description: 查询医学知识、术语或核实证据时使用。普通聊天不触发。
version: "1.0.0"
invocation: both
tools: [rag_retrieval, web_search]
---
缺主题则追问。先检索本地资料，无证据且允许联网时仅查询通用主题。按结论、证据编号和适用限制整理，冲突时列出不同来源。无可靠证据时说明缺口并停止，不虚构引用。
