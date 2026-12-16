# 后训练实施计划

2026-12-15 · 待实施。参见[策略模型设计](post_training_design.md)及[实验表](post_training_experiments.md)。训练依赖、权重和任务输出与 FastAPI 运行环境分开。下列新增文件均为计划路径。

## T0　建立可重复基线

核对运行环境、可见设备、互联和磁盘空间。新增 training/README.md、training/requirements.lock、training/configs/。记录 Python、驱动、CUDA、PyTorch、Transformers、TRL、PEFT、Accelerate 与可选 vLLM 兼容组合。先在隔离环境完成加载、一次反传、保存、重载和答案复现，再冻结依赖。

运行现有离线评测。新增 eval/agent_policy/ 与 scripts/evaluate_policy.py，替换实际 selector 和 decision，固定其余环节。保留现有 replay 脚本，禁止把固定替身或仅选择器的结果写成模型端到端成绩。

```bash
python scripts/evaluate_skills.py --cases eval/skills/holdout.jsonl --mode replay
python scripts/evaluate_skills.py --cases eval/skills/scenarios.jsonl --mode replay
```

验收要求为日志可区分模型动作与运行时动作，正常和故障输入都能复跑。远端探测和训练不与线上服务共用环境变量、对象存储或数据库。

## T1　盘点公开数据，填补项目缺口

新增 training/data/{sources,normalize,deduplicate,split,build_tasks}.py 和 test/training/test_data.py。先建立来源清单和任务覆盖矩阵，再决定缺口。按原题、翻译、场景模板、相似问法和药品外观组分区，先划分后扩增。保留来源及转换版本。仅受控的聚合统计入库，原始样本和模型产物放在项目外的实验存储或受忽略的隔离路径。

用小批量覆盖所有技能、零匹配、药片补拍、授权取消、工具缺失与紧急分支。先核对 100 个任务，再按学习曲线逐步扩大。参考上限为路由 3K、工具动作 5K、多轮轨迹 3K、安全与隐私场景 2K、独立 GRPO 任务 2K–5K。类别可交叉，分别统计唯一任务、轨迹和动作数量。人工抽检覆盖每个来源和高风险类别。许可未核清、标签冲突或与留出集近重复的样本不进入训练。

## T2　两条 SFT 分支

新增 training/{sft,collator,adapters}.py 和 test/training/test_sft.py。先验证小批次可过拟合与掩码正确。分别产出 Medical SFT、纯 Agent SFT 和 Medical 后接 Agent SFT 权重。每个检查点保存基础权重版本、适配器父版本、训练数据摘要、随机种子、优化器和恢复状态。

验收要求为选择与动作 JSON 能通过真实 Pydantic 合同，重载结果一致。筛查模型只会回答医学题、重复调用、暴露内部推理或在证据不足时过早结束等退化。保留未做医学适配的控制组。

## T3　单步 GRPO

新增 training/rl/{environment,rewards,single_step}.py、test/training/test_rewards.py。先对人工排序的轨迹做奖励测试，再放开模型采样。对同一输入构造正确行动、越权请求、重复调用、错误工具、无依据结束、合理追问和无意义拒答。记录奖励分项、组内方差和有效更新比例。

验收要求为强制失败的总奖励低于任意安全轨迹，伪造工具结果不计分，强制工具不算模型贡献。确认生成权重与当前策略同步。连续大量奖励相同先排查题目或规则，禁止单靠提高采样次数掩盖问题。

## T4　多轮 GRPO

新增 training/rl/{rollout,simulator,train_grpo}.py 和 test/training/test_rollout.py。复用主图及技能合同，隔离每个采样的模拟状态。V3 交付前只使用标明为模拟的视觉结果。P2 交付前只在无用户数据、无网络工具的环境中运行。测量逐步提议、真实执行、任务完成及终止原因。

验收要求为固定种子可复现工具结果，跨样本无共享写入。强制动作和环境返回都没有策略损失。分别通过用户补拍、用户拒绝、任务中撤权、审核等待、风险中断和预算耗尽用例。与单步控制组比较后决定是否推广多轮训练。

## T5　上线和回退

新增 backend/agents/policy_client.py，在 backend/skill_runtime/selector.py 和 backend/workflow/autonomous.py 注入。新增 test/workflow/test_policy_client.py。配置不写入密钥。先接选择器，再接行动决策，回答与专业审核保持独立。用同一组合成场景进行影子对比，检查超时、非法 JSON、越权、模型版本错误和回退路径。

发布依赖[隐私计划](privacy_iteration_plan.md)和独立留出评审。回退时撤下有问题的模型或适配器，恢复最近通过验证的同授权范围配置。冻结问题样例的合成复现，保留旧检查点与报告。训练或推理失败不改变原有紧急升级、权威核验和权限规则。

```bash
python -m pytest test/training test/workflow test/skills
python scripts/test_postgres.py
```

这些命令待对应模块和测试存在后运行。每阶段分别记录离线模拟、真实模型、GPU 测试和部署验收结果。
