# 隐私治理迭代计划

2026-12-15 · 全部待实施。以[设计与接口](privacy_design.md)为准。P1 是接入新图片与策略模型的共用前置工作。

## P1　梳理数据流，统一授权判断

1. 沿 backend/api/routes.py、workflow/{memory,turns,autonomous}.py、agents/agent_llm.py、skill_runtime/{selector,review}.py、rag/ 和 skills/ 列出服务调用、落库和诊断路径。逐条登记目的、字段、接收方、部署区域、期限、删除方式与责任人。
2. 新增 backend/privacy/{policy,grants,events}.py、backend/api/privacy_routes.py，注册到 backend/app.py。在 backend/schemas.py 定义用途和授权版本。在 backend/migrations/ 的最新编号后新增迁移，保留已执行文件及摘要。
3. 先用合成标识符和模拟接收方建立测试。旧报告授权接口委托给同一服务。所有未知用途和未配置接收方无法外发。

验收用 test/api/test_privacy_grants.py、test/knowledge/test_privacy_migration.py，覆盖新用户默认值、旧授权不扩权、双用户隔离、重复确认、过期和并发撤回。每个出口都有字段白名单和对应测试，否则保持关闭。

## P2　最小输入与本地模式

新增 backend/privacy/{projection,pseudonyms,providers}.py。让选择、意图、记忆、生成、审核、嵌入、重排、搜索与药品查询逐一使用受控调用。区分设备本地和私有服务器。预先准备本地模型与索引清单，离线运行期间不触发依赖下载。客户端在离开设备前完成模式选择，完全本地版本不得依赖远程登录、静态资源或遥测。

验收用 test/workflow/test_private_inference.py。记录合成用例中每个模拟接收方实际收到的参数。姓名、病历号、带定位照片、旧计划、私有技能、工具异常分别放入测试哨兵。断网运行从图片到结果的完整路径，断言没有外部请求。缺模型时提示不可用，紧急检查仍生效。远程调用拒绝后不得更换服务商重试。

## P3　生命周期与可撤回状态

改 backend/attachments/lifecycle.py、storage/minio.py、workflow/{turns,memory}.py、health/service.py 和 skill_runtime/repository.py。实现临时会话存储适配器、一次性附件句柄、加密存储与密钥版本，复用已有删除任务和来源失效关系。写入前与重放前重验授权。清理任务按对象幂等，外部回执独立跟踪。

验收用 test/knowledge/test_privacy_lifecycle.py。测试上传中断、删除时推理仍在运行、对象存储清理失败再试、缓存重放、备份恢复和撤销后重新登录。临时样本在旧消息、任务、对象、索引与诊断中均不可回读。检查授权记录仍能解释已发生的处理且不含正文。

## P4　隐私中心和上线演练

新增 frontend/src/components/PrivacyCenter.vue、PrivacyPreview.vue，接入 App.vue、api.js 和现有报告与计划界面。展示实际处理位置、即将发送的字段、用途、保留期限、记忆内容、授权开关和清理回执。训练用途固定显示关闭。核对旧「仅本轮使用」文案与实际保存范围相符。

用 frontend/test/privacy.test.mjs 和离线浏览器验证桌面、窄屏、切换账号和迟到响应。发布前提交数据流清单、服务商复核、影响评估记录、加密轮换与恢复演练结果。任何未验证的渠道维持关闭。

## 每轮验证与回退

```bash
python -m pytest test/api test/workflow test/knowledge
python scripts/test_postgres.py
node --test frontend/test/*.test.mjs
npm --prefix frontend run build
```

数据库集成只使用专用临时库。分开记录模拟、隔离环境、真实部署结果。回退时先阻止新增外发和持久化，保留撤回与删除入口、已生效的限制和既有迁移。若设备本地能力不足，明确关闭对应能力并保留静态安全提示。
