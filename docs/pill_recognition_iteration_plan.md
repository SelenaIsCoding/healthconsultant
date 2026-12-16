# 药品图像识别迭代计划

2026-12-15 · 全部待实施。按[识别设计](pill_recognition_design.md)执行。离线研究可以立即开展。接收真实用户图片依赖[隐私计划](privacy_iteration_plan.md)中的 P1–P3，产品发布还需 P4。

| 阶段 | 交付文件与操作 | 放行依据 |
| --- | --- | --- |
| V0 数据可用性 | 新增 eval/pills/sources.md、scripts/audit_pill_sources.py。按来源记录版本、授权证明、允许训练或仅评测、再展示权、图像校验和和重复组。先验证公开包，再输出大陆品种缺口表 | 每个条目标为可研究、可部署或隔离。无可用授权或无合格国内映射时，才进入定向补采。原图和权重放在忽略目录 |
| V1 离线基线 | 新增 backend/vision/{quality,features,index,ranking}.py 和 scripts/evaluate_pills.py。先单枚裁剪与精确图搜图，比较图像、刻印、联合重排和双面输入 | 输出分市场、分剂型、分图像质量的评测表，固化划分与校准参数。出现同图跨集时整轮作废 |
| V2 分流与本地处理 | 改 backend/attachments/lifecycle.py、api/routes.py、health/service.py、workflow/{graph_state,nodes}.py。图片分类早于报告确认，报告、药品和混合输入各自传参。新增 backend/skills/pill_recognition.py | 单独拍药片不会被要求核对报告指标。报告授权关闭时仍可在获准的本地链路识别药片。非药品无药名输出 |
| V3 接入主图 | 改 backend/skill_runtime/{models,permissions,planner}.py、workflow/{action_runtime,autonomous}.py、skills/{medicine_reader,executor}.py，登记工具和进度。更新根目录 skills/medication-guidance/SKILL.md 的工具、版本和索引 | 实拍输入按视觉观察、独立核验、未确认或权威记录匹配执行。手选与自动路径一致，旧的纯文本药品查询可用 |
| V4 交互与灰度 | 新增 frontend/src/components/PillCandidates.vue，接入 App.vue、api.js、附件预览和执行轨迹。用后端能力标志限制允许展示的目录 | 390 与 1250 像素宽度下核对单面、补拍、候选、拒识、撤权与误服风险。检查用户不能把相似候选一键变成已确认身份 |

## 评测切分与指标

- 参考库与手机查询图按独立采集会话切分。已知组允许同一产品的不同拍摄，未知组整种产品排除出参考库。不同面、裁剪图、相同原图的增强版按组分配。校准集和最终测试集分开，避免在测试集调整阈值。
- 对已知组报告产品级 Recall@1、Recall@3、拒识率和正确候选覆盖率。分母包括被拒识的查询。未知误接纳率为库外样本中仍返回药名的比例。另报有候选时的错配率、补拍前后同题成功率、端到端 p95 及样本量。包装 OCR 独立报告批准文号整串准确率。
- 单独建立高相似不同药品、无刻印、遮挡、反光、多药片、糖果、缺图库、权威接口不可用与权威记录冲突测试。以校准结果和专业审核确定产品阈值，不能把研究集召回率外推到大陆用户。
- 确定性门槛为纯图片身份确认、用户原图外发、误服紧急分支被阻塞和越权展示均为零例。未取得合格国内库、未完成审核或安全用例失败时保持候选名称关闭。

## 回归与回退

增加 test/skills/test_pill_recognition.py、test/api/test_pill_attachments.py、test/workflow/test_pill_routing.py、frontend/test/pills.test.mjs。覆盖绑定不同用户的文件、误选报告、两个面顺序颠倒、重新授权后重放、补拍期间删除文件、同一组合中报告与药片分别核对。混合输入时 complete_report 仅比较报告子集，强制步骤的 files 和查询按各自输入逐一匹配。

以下命令在对应交付完成后运行，索引更新要检查差异只涉及预期包。

```bash
python -m backend.skill_runtime.validate --write
python -m backend.skill_runtime.validate
python -m pytest test/skills test/api test/workflow
python scripts/test_postgres.py
node --test frontend/test/*.test.mjs
npm --prefix frontend run build
```

回退时关闭视觉入口与产品候选展示，撤销药品图像句柄，恢复上一版经审核目录。无有效目录时仅保留文字核验与补充提示。禁止回退到把药片图传给报告模型的路径。
