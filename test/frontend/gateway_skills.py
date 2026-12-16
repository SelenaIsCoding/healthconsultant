"""Opt-in loopback-only browser integration with disposable PostgreSQL and stub providers."""

import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

import httpx
import uvicorn
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
HOST = "127.0.0.1"


def port():
    with socket.socket() as server:
        server.bind((HOST, 0))
        return server.getsockname()[1]


def wait_for_gateway(url):
    for _ in range(100):
        try:
            if (
                httpx.get(url + "/api/health", timeout=1, trust_env=False).status_code
                == 200
            ):
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.1)
    raise RuntimeError("Loopback gateway unavailable")


def browser_checks(url, prompts):
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(
            service_workers="block", viewport={"width": 1250, "height": 840}
        )
        page.route(
            "**/*",
            lambda r: (
                r.continue_() if r.request.url.startswith(url + "/") else r.abort()
            ),
        )
        page.set_default_timeout(6000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.goto(url)
        page.get_by_role("tab", name="注册").click()
        page.get_by_label("用户名").fill("synthetic-browser")
        page.get_by_label("密码").fill("synthetic-password")
        page.get_by_role("button", name="创建账号").click()
        composer = page.locator(".composer textarea")
        page.locator(".skill-open").wait_for()

        def choose(name):
            composer.focus()
            page.keyboard.insert_text("$" + name)
            composer.press("Enter")
            page.get_by_role("button", name="移除" + name).wait_for()

        def send(content):
            composer.fill(content)
            with page.expect_response(
                lambda r: r.url.endswith("/messages/stream")
            ) as pending:
                composer.press("Enter")
            assert pending.value.status == 200
            assert "event: done" in pending.value.text()
            expect(page.locator(".skill-chip")).to_have_count(0)
            return pending.value.request.post_data_json

        choose("报告解读")
        payload = send("请解读报告")
        assert payload["requested_skills"] == ["official/report-analysis"]
        page.locator(".run-strip").get_by_text("暂停").click()
        page.reload()
        page.locator(".run-strip").get_by_text("已暂停", exact=False).wait_for()
        page.locator(".run-strip").get_by_text("继续").click()
        page.get_by_role("button", name="移除继续任务").wait_for()
        assert send("我还没有上传")["expected_revision"] > 0
        page.locator(".run-strip").get_by_text("退出").click()
        expect(page.locator(".run-strip")).to_have_count(0)

        choose("健康档案")
        send("记录散步偏好")
        page.get_by_text("核对档案", exact=True).click()
        page.get_by_label("本人提供的内容").fill("散步")
        page.get_by_text("预览变更", exact=True).click()
        page.get_by_text("确认保存", exact=True).click()
        expect(page.locator(".run-strip")).to_have_count(0)
        page.locator(".skill-nav").get_by_text("个人档案", exact=False).click()
        page.get_by_text("偏好 · 散步", exact=True).wait_for()
        page.locator(".panel-close").click()
        choose("医学循证")
        composer.fill("不应进入新对话")
        page.locator(".new-chat-btn").click()
        expect(composer).to_have_value("")
        expect(page.locator(".skill-chip")).to_have_count(0)
        plans = page.locator(".skill-nav").get_by_text("健康计划", exact=False)
        plans.click()
        page.get_by_text("＋ 制定计划", exact=True).click()
        page.get_by_label("目标", exact=True).fill("合成目标甲")
        page.get_by_label("里程碑 1", exact=True).fill("记录")
        page.get_by_text("＋ 添加里程碑").click()
        page.get_by_label("里程碑 2", exact=True).fill("复盘")
        page.get_by_label("依赖第 1 项").check()
        page.get_by_text("预览变更", exact=True).click()
        page.get_by_text("返回修改", exact=True).click()
        expect(page.get_by_text("确认保存", exact=True)).to_have_count(0)
        page.get_by_text("预览变更", exact=True).click()
        page.get_by_text("确认保存", exact=True).click()
        page.get_by_text("调整计划与授权", exact=True).wait_for()
        expect(page.get_by_text("在对话中继续", exact=True)).to_have_count(0)
        page.get_by_text("调整计划与授权", exact=True).click()
        expect(page.get_by_role("checkbox", name="已完成").last).to_be_disabled()
        page.get_by_role("checkbox", name="已完成").first.check()
        expect(page.get_by_role("checkbox", name="已完成").last).to_be_enabled()
        page.get_by_label("允许在我选择此计划时发送给云端模型").check()
        page.get_by_text("预览变更", exact=True).click()
        page.get_by_text("授权从 仅保存 改为 允许云端处理").wait_for()
        page.get_by_text("确认保存", exact=True).click()
        page.get_by_text("复盘 · 可推进").wait_for()
        page.locator(".panel-close").click()
        page.locator(".new-chat-btn").click()
        page.locator(".skill-open").wait_for()
        plans.click()
        page.get_by_text("在对话中继续", exact=True).click()
        page.get_by_role("button", name="移除合成目标甲").wait_for()
        assert "合成目标甲" not in str(prompts)
        selection = send("继续上次的目标")
        assert selection["plan_id"] and selection["plan_revision"] == 2
        assert "合成目标甲" in str(prompts)
        page.locator(".skill-nav").get_by_text("◇ 技能", exact=True).click()
        page.get_by_text("＋ 创建个人技能", exact=True).click()
        for label, value in [
            ("英文标识", "weekly-review"),
            ("技能名称", "每周运动复盘"),
            ("在什么情况下使用", "每周总结"),
            ("必要输入", "运动时长"),
            ("预期输出", "周报"),
            ("停止条件", "缺少记录"),
        ]:
            page.get_by_label(label).fill(value)
        page.get_by_label("输出模板").select_option("weekly-review")
        page.get_by_text("校验并预览", exact=True).click()
        page.locator("pre").filter(has_text="本周记录").wait_for()
        page.get_by_text("确认发布", exact=True).click()
        weekly = page.locator("summary").filter(has_text="每周运动复盘")
        weekly.click()
        page.get_by_role("button", name="编辑", exact=True).click()
        page.get_by_label("预期输出").fill("进度摘要")
        page.get_by_text("校验并预览", exact=True).click()
        page.get_by_text("确认发布", exact=True).click()
        expect(weekly).to_contain_text("v2")
        weekly.click()
        page.get_by_text("版本 1", exact=True).click()
        page.get_by_text("确认回滚为新版本", exact=True).click()
        expect(weekly).to_contain_text("v3")
        page.locator(".panel-close").click()
        choose("每周运动复盘")
        page.get_by_role("button", name="移除每周运动复盘").click()
        page.locator(".new-chat-btn").click()
        expect(page.locator(".run-strip")).to_have_count(0)
        choose("健康规划")
        send("请帮我安排记录目标")
        page.get_by_text("核对计划", exact=True).click()
        expect(page.get_by_label("目标", exact=True)).to_have_value("整理记录")
        expect(page.get_by_label("里程碑 2", exact=True)).to_have_value("复盘")
        expect(page.get_by_label("依赖第 1 项")).to_be_checked()
        expect(
            page.get_by_label("允许在我选择此计划时发送给云端模型")
        ).not_to_be_checked()
        page.get_by_label("目标", exact=True).fill("调整后的记录计划")
        page.get_by_text("预览变更", exact=True).click()
        page.get_by_text("确认保存", exact=True).click()
        expect(page.locator(".run-strip")).to_have_count(0)
        plans.click()
        page.get_by_text("调整后的记录计划 · 进行中", exact=True).wait_for()
        assert not errors, errors
        browser.close()


def run():
    from backend.app import app
    from backend.db_utils import init_db
    from backend.schemas import RouterResult
    from backend.workflow import medical_graph
    from backend.agents.agent_llm import OpenaiApi

    prompts = []

    async def intent(self, instruction):
        prompts.append(instruction)
        question = json.loads(instruction)["current_user_input"]
        label = (
            "general_chat"
            if "偏好" in question or "目标" in question
            else "report_interpretation"
        )
        return RouterResult(primary_label=label, task_labels=[label], risk_level="low")

    async def ask(self, **kwargs):
        prompts.append(kwargs)
        data = json.loads(kwargs["prompt"])
        if "answer" in data:
            return '{"approved":true}'
        if data.get("user") == "请帮我安排记录目标":
            if not data["observations"]:
                return '{"action":"call_tool","tool_name":"rag_retrieval","purpose":"查询记录方式"}'
            return json.dumps(
                dict(
                    action="answer",
                    purpose="预览",
                    plan_draft=dict(
                        goal="整理记录",
                        items=[dict(title="记录"), dict(title="复盘", depends_on=[0])],
                    ),
                )
            )
        if "合成目标甲" in str(kwargs):
            return '{"action":"ask_user","purpose":"复盘","question_field":"change"}'

        return '{"action":"answer","purpose":"fixture"}'

    init_db()
    import psycopg
    from types import SimpleNamespace

    with psycopg.connect(
        os.environ["APP_DATABASE_URL"].replace("postgresql+psycopg://", "postgresql://")
    ) as db:
        db.execute(
            "INSERT INTO knowledge_bases(id,name,embedding_model,visibility) VALUES ('kb','合成资料','test','public')"
        )
        db.execute(
            """INSERT INTO documents(id,knowledge_base_id,filename,file_path,parse_status,embedding_status,chunk_count)
            VALUES ('doc','kb','synthetic','synthetic','completed','completed',1)"""
        )
        version = db.execute(
            """INSERT INTO source_versions(document_id,version_no,title,source_type,status,parser_version)
            VALUES('doc',1,'synthetic','test','active','test') RETURNING id"""
        ).fetchone()[0]
        db.execute(
            """INSERT INTO chunks(id,knowledge_base_id,document_id,chunk_index,content,metadata,embedding,source_version_id)
            VALUES ('chunk','kb','doc',0,'整理记录后复盘','{}',array_fill(1.0::real,ARRAY[1024]),%s)""",
            (version,),
        )

    async def retrieve(**kwargs):
        doc = SimpleNamespace(
            doc_id="chunk",
            title="合成资料",
            content="整理记录后复盘",
            source="fixture",
            score=0.9,
            metadata={"source_version_id": str(version)},
        )
        return SimpleNamespace(queries=[], rag_context="", final_docs=[doc])

    async def risk(*args, **kwargs):
        return dict(risk_level="low", requires_emergency=False)

    async def answer(*args, **kwargs):
        return "整理记录后复盘 [E1]。草稿尚未保存。"

    backend_port = port()
    gateway_port = port()
    config = uvicorn.Config(
        app, host=HOST, port=backend_port, log_level="error", access_log=False
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    with patch.object(medical_graph.AnswerBot, "run", answer), patch.object(
        medical_graph.RiskReg, "run", risk
    ), patch.object(
        medical_graph, "init_rag_pipeline", lambda: SimpleNamespace(run=retrieve)
    ), patch.object(
        medical_graph.IntentReg, "run", intent
    ), patch.object(
        OpenaiApi, "__init__", lambda self: None
    ), patch.object(
        OpenaiApi, "_aask", ask
    ):
        thread.start()
        node = subprocess.Popen(
            ["node", "server/index.js"],
            cwd=ROOT / "frontend",
            env=dict(
                os.environ,
                NODE_HOST=HOST,
                NODE_PORT=str(gateway_port),
                NODE_ENV="production",
                PYTHON_API_BASE=f"http://{HOST}:{backend_port}",
            ),
        )
        try:
            url = f"http://{HOST}:{gateway_port}"
            wait_for_gateway(url)
            browser_checks(url, prompts)
        finally:
            node.terminate()
            node.wait(timeout=5)
            server.should_exit = True
            thread.join(timeout=5)


if __name__ == "__main__":
    os.environ["LC_ALL"] = "C"
    import pgserver

    with tempfile.TemporaryDirectory(dir="/tmp") as directory:
        with pgserver.get_server(Path(directory) / "db") as server:
            os.environ.update(
                APP_DATABASE_URL=server.get_uri(),
                RAG_DATABASE_URL=server.get_uri(),
                AGENT_SKILLS_ENABLED="true",
                SKILL_COMPOSITION_ENABLED="true",
                SKILL_PLANS_ENABLED="true",
                SKILL_CREATOR_ENABLED="true",
                KNOWLEDGE_ENABLED="false",
                WEB_SEARCH_ENABLED="false",
                MENTAL_REVIEW_API_URL="",
                NMPA_DRUG_API_URL="",
            )
            run()
    print("Gateway browser checks passed")
