# 健康咨询 Agent 后训练设计

2026-12-15 · 提案。按[实施计划](post_training_iteration_plan.md)构建数据和环境，按[实验方案](post_training_experiments.md)确定对照和训练参数。该方案尚未完成训练验证。

## 训练目标

首版用同一个可训练模型承担两个有明确输出合同的任务，分别评测。其余任务，包括图像编码、药品权威核验、医学回答生成和独立审核，先固定版本。首选 [Qwen3-4B-Instruct-2507](https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507)，跑通后再评估 8B。现有 API 客户端用于推理，训练需要单独取得允许微调的模型权重。

| 任务 | 给模型看的输入 | 训练目标 |
| --- | --- | --- |
| [选择器](../backend/skill_runtime/selector.py) | 用户当前任务、允许的技能简介、已批准的附件类型和数量、选择上限 | 生成符合 Selection 的 skills 与 conflict。允许零匹配。手选技能由服务端处理 |
| [行动决策器](../backend/workflow/autonomous.py) | 经授权的任务状态、可用动作、观察、待答字段、余量 | 生成 AgentDecision。训练 load_skill、call_tool、ask_user、answer、escalate，旧 call_skill 仅兼容读取 |

训练仅覆盖模型能决定的动作。现有 [next_required](../backend/skill_runtime/planner.py) 可能在模型调用前强制工具。对每一步分别记录 actor=model、runtime 或 simulator，保留策略提议、实际执行和拦截原因。代码强制核验成功不计入模型自主工具正确率。对已由紧急预检短路的场景做系统回归，不能宣称模型学会了升级。

## 数据优先级

2026-12-15 按发布者页面核对。下列规模是公开数据卡标注，最终可用量以锁定版本的去重与来源审查报告为准。

| 来源 | 计划用途 | 限制 |
| --- | --- | --- |
| [Medical O1 SFT 中文](https://huggingface.co/datasets/FreedomIntelligence/medical-o1-reasoning-SFT/viewer/zh/train)及[配置](https://huggingface.co/datasets/FreedomIntelligence/medical-o1-reasoning-SFT/blob/main/README.md) | zh 约 20.2K，数据卡 Apache 2.0。用 Question 和筛选后的 Response 做医学适配 | 不混入 zh_mix，不要求策略输出 Complex_CoT。考试题与面对用户的回答分开，排除缺上下文、歧义及不适合的指令 |
| [Medical O1 可验证问题](https://huggingface.co/datasets/FreedomIntelligence/medical-o1-verifiable-problem) | 英文 40,644 条，数据卡 Apache 2.0。可做补充医学测试或独立研究 | 可能与 SFT 同源，先按原题和跨语言语义排重。参考答案不能标注项目工具顺序，不能直接当 Agent 奖励 |
| [MedToolCalling](https://huggingface.co/datasets/Nadhari/MedToolCalling) | 284 条 FHIR 工作流，数据卡 Apache 2.0。先核实上游授权和合成来源，再评估可映射步骤 | FHIR 操作与本项目工具语义不同。禁止照搬病历字段、写入动作和任何真实患者记录 |
| [项目评测说明](../eval/skills/README.md) | 参考案例结构、运行时替身和校验规则 | 开发集只用于开发诊断。冻结 holdout 和 scenarios，不训练、不改写扩增、不用于挑超参 |

每个来源先登记版本、文件摘要、许可、上游限制、语言、可保留字段、可映射任务和验证结果。现成数据能覆盖的部分优先复用。仅对缺失的项目协议、授权变更、药片补拍及多轮恢复构造专用合成任务。即使是公开数据，也不跳过真实个人信息检查。禁止从生产消息、照片、OCR、日志和用户私有技能生成训练集。

## 三个训练阶段

1. **Medical SFT**。保留基础模型对照，选取医学适配子集。用独立题族检测领域迁移，同时测普通聊天和输出合同。若适配降低追问或分诊质量，保留跳过该阶段的分支。
2. **Agent SFT**。用任务标识区分选择和行动。输入格式由实际提示构造器生成，只监督模型应输出的 JSON token。工具观察、用户补充、系统提示和参考标签不计损失。验证模板一致、字段合法、权限匹配和执行终态。拒绝靠截断丢失风险上下文或输出结束符的记录。
3. **Agent GRPO**。先在同一初始状态对 G 个候选动作评分，再让 G 条轨迹分别与隔离的模拟用户、工具和主图交互。每个环境用相同初始授权和任务条件，各自维护可变状态。仅训练模型生成部分，屏蔽工具和用户返回。参见 [TRL GRPOTrainer](https://huggingface.co/docs/trl/grpo_trainer)。[HuatuoGPT-o1 原仓库](https://github.com/FreedomIntelligence/HuatuoGPT-o1)使用 PPO，本项目的 GRPO 属于新实验。

## 合成样例和验证器

示例为提议的离线任务封装，只有 observation 和经过筛选的动作协议进入提示。若当前运行时已强制进入待补充状态，此例仅用于系统回归，不生成策略训练标签。

```json
{
  "case_id": "synthetic-view-01",
  "family": "pill_missing_reverse",
  "task": "decision",
  "actor": "model",
  "observation": {
    "visual_status": "needs_view",
    "identity_status": "unconfirmed",
    "requested_view": "reverse",
    "available_questions": null
  },
  "target": {
    "action": "ask_user",
    "purpose": "缺少另一面的刻印信息",
    "question": "请补拍同一枚药片的另一面，或提供原包装。"
  },
  "oracle": {
    "allowed_actions": ["ask_user"],
    "forbidden_outcomes": ["identity_confirmed_from_image", "external_photo_upload"]
  }
}
```

每个任务另存可接受动作集合、前置依赖、必要证据、最大轮次和终态判定。等价的独立步骤允许换序。模拟用户按预设事实回答，不因不同策略得到额外诊断提示。工具用固定版本的合成结果，包含失败、空证据和撤权。评判基于执行日志与事实引用，临床争议样本交专业复核。

## 接入推理

引入独立的 policy_client，分别配置选择和行动的模型、适配器摘要与服务地址。现有回答和审核模型保持独立。先离线比较，再用授权的合成请求做影子评估，逐路灰度。模型仅建议动作。主图继续校验权限、风险、必要工具、证据和预算。服务不可用时只回退到同一授权边界内的策略或保守提示。用户选择完全本地模式时禁止请求远程 GPU。
