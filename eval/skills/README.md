# 技能离线评测

开发集 dev.jsonl 包含 51 个合成样例，holdout.jsonl 包含 15 个独立编号的留出样例。每行记录合成输入、授权与附件、预期根、必要动作、禁止工具、允许终态、引用类型和风险分支。

从仓库根目录运行 `python scripts/evaluate_skills.py --cases eval/skills/holdout.jsonl --mode replay`。脚本运行编译后的主图，使用固定意图、关键词选择和外部服务替身。实际记录调用序列、终态、引用类型、进度和耗时。补充场景使用 `--cases eval/skills/scenarios.jsonl`。结果不能用于推断真实模型质量和服务成本。

开发集故障样例的 `fault` 指向固定白名单内的工具实现或技能正文加载器。评测仅在该样例执行期间令对应实现抛出异常，保留真实的重试、错误转换和图路由。输出 `fault_calls` 记录实际触发次数。原始主图不加载技能正文，自动选择不会触发显式创建器，这些路径的零次调用不能计为故障处理成功。

## 可选的真实模型选择评测

仅在允许向配置的模型服务发送合成数据并承担 API 费用时运行 `python scripts/evaluate_skills.py --cases eval/skills/holdout.jsonl --mode live-selector`。脚本校验文件 SHA-256，跳过急症样例，逐条提交其余 14 条合成首轮问题、模拟意图、附件数量、可自动选择的官方技能简介和输出约束。使用项目模型配置，SDK 可能重试。无需数据库，不读取用户私有技能或报告正文。
