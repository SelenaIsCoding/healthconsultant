# 测试目录

测试按被测模块归档。新增测试请放到对应目录，并遵循 pytest 的
`test_*.py` 文件名和 `test_*` 函数命名约定。

## 交互式实验

打开 [wiki_rag.ipynb](wiki_rag.ipynb)，选择安装项目依赖、ipykernel 和 pgserver 的环境，从头运行。默认实跑离线检索并读取历史模型结果。设置 `run_full_suite=True` 可追加完整回归，`use_bge=True` 会调用计费向量服务。保存到 Git 前清空输出。

## 目录结构

- `agents/`：意图路由、风险判断及其他 agent 行为测试。
- `api/`：API、认证、请求模型、文件服务和工作流节点测试。
- `skills/`：技能调度及医疗、心理、报告解读技能测试。
- `rag/`：Hybrid Search 与检索相关测试。

不要把 API 密钥、真实患者数据、向量数据库或评估输出提交到仓库。

## 运行测试

运行项目的离线测试：

```bash
python -m pytest test/agents test/api test/skills
```

运行某一类或单个测试：

```bash
python -m pytest test/api
python -m pytest test/agents/test_structured_router.py
```

## 隔离回归与开发基线

本轮验证使用 Python 3.11，项目依赖外另装 pgserver==0.1.4。用 python scripts/test_postgres.py 在独立临时集群跑回归。普通 python -m pytest test 未设置 TEST_DATABASE_URL 时跳过数据库用例。集成 fixture 会清表，勿指向业务库。

运行 python -m scripts.eval_wiki_rag 测量合成资料的原文召回，结果在 .private/eval/dev-baseline.json。无需外部模型。正式问答评测需单独提供模型与审核资料。
