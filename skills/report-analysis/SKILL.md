---
name: report-analysis
display_name: 报告解读
description: 用户要求解读已上传的检查报告或比较已确认的历史指标时使用。仅询问术语时走医学循证。
version: "1.0.0"
invocation: both
tools: [report_reader]
children: [medical-research]
resources:
  - references/comparison.md
  - assets/summary.md
---

1. 检查本轮可用报告。缺报告或字段待确认时，请求补充并暂停。
2. 用 report_reader 读取结构化报告。比较多份报告时才读取 references/comparison.md。
3. 需要解释指标含义时请求 medical-research，并保存证据编号。
4. 按 assets/summary.md 整理指标、来源与局限。缺少证据时明确标记。

完成条件为每个引用的数值都有来源，待确认项未参与比较，输出交给主图复核。
