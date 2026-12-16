"""Offline browser smoke test against built assets with a synthetic HTTP fixture."""

import json
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]


def check(browser, width):
    context = browser.new_context(
        offline=True, service_workers="block", viewport={"width": width, "height": 840}
    )
    page = context.new_page()
    requests = []
    errors = []
    uploads = []
    pending_files = []
    reports = [
        dict(
            file_id="report-" + key,
            name=key.upper() + ".pdf",
            status="ready",
            metadata={"report": {}},
        )
        for key in ("b", "c")
    ]
    metrics = [
        dict(
            file_id="report-" + key,
            date=day,
            name="TG",
            unit="mmol/L",
            value="1",
            comparable=True,
            source=dict(page=1),
        )
        for key, day in [("b", "2025-03-01"), ("c", "2025-01-01"), ("x", "2024-01-01")]
    ]
    delay_files = False
    page.on("pageerror", lambda err: errors.append(str(err)))
    entries = [
        dict(item, skill_id="official/" + item["name"], origin="official", enabled=True)
        for item in json.loads((ROOT / "skills/index.json").read_text())
    ]

    def handle(route):
        path = route.request.url.split("https://synthetic.test/")[-1]
        if not path.startswith("api/"):
            file = ROOT / "frontend/dist" / (path or "index.html")
            if file.is_file() and file.resolve().is_relative_to(ROOT / "frontend/dist"):
                return route.fulfill(path=file)
            return route.abort()
        if path == "api/files" and route.request.method == "POST":
            uploads.append(route)
            return
        if path == "api/files" and delay_files:
            pending_files.append(route)
            return
        if path == "api/health-records":
            return route.fulfill(json={"metrics": metrics})
        if path.endswith("/stream"):
            requests.append(route.request.post_data_json)
            if len(requests) == 1:
                return route.fulfill(
                    content_type="text/event-stream", body='data: {"type":"start"}\n\n'
                )
            return route.fulfill(
                content_type="text/event-stream",
                body='data: {"type":"done","messages":[]}\n\n',
            )
        data = {
            "conversations": [
                {"conversation_id": "a", "title": "合成会话 A"},
                {"conversation_id": "b", "title": "合成会话 B"},
            ],
            "messages": [],
            "files": reports,
            "runs": (
                [
                    dict(
                        skill_run_id="run-b",
                        selected_skills=["official/report-analysis"],
                        revision=3,
                        status="waiting_input",
                        file_ids=["report-b", "report-c"],
                    )
                ]
                if path.endswith("/b/skill-runs")
                else []
            ),
            "capabilities": dict(
                enabled=True, creator=True, composition=True, plans=True
            ),
            "skills": entries,
        }
        route.fulfill(json=data)

    page.route("**/*", handle)
    page.add_init_script(
        """localStorage.setItem('healthconsultant_user',JSON.stringify({username:'合成用户'}));localStorage.setItem('healthconsultant_token','synthetic');"""
    )
    page.set_default_timeout(4000)
    page.goto("https://synthetic.test/")
    composer = page.locator(".composer textarea")
    page.locator(".skill-open").wait_for()
    composer.focus()
    page.keyboard.insert_text("$报告")
    composer.press("Enter")
    page.locator(".skill-chip").wait_for()
    page.locator(".skill-open").click()
    page.get_by_role("option", name="◇ 医学循证").click()
    assert page.locator(".skill-chip").count() == 2
    page.locator(".skill-open").click()
    page.screenshot(path=str(ROOT / f"docs/skills-{width}.png"))
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    composer.press("Escape")
    page.get_by_role("button", name="移除报告解读").click()
    composer.fill("合成咨询")
    composer.press("Enter")
    page.get_by_role("button", name="重试", exact=True).click()
    page.wait_for_function("!document.querySelector('.skill-chip')")
    assert requests[0] == requests[1] and requests[0]["request_id"]
    assert (
        len(requests) == 2
        and requests[0]["content"] == "合成咨询"
        and requests[0]["requested_skills"] == ["official/medical-research"]
    ), requests
    composer.focus()
    page.keyboard.insert_text("/")
    page.get_by_role("option", name="创建技能").click()
    page.get_by_text("创建个人技能").wait_for()
    page.locator(".panel-close").click()
    with page.expect_request(
        lambda r: r.url.endswith("/api/files") and r.method == "POST"
    ):
        page.locator('input[type="file"]').set_input_files(
            {"name": "demo.pdf", "mimeType": "application/pdf", "buffer": b"synthetic"}
        )
    page.locator(".file-chip").wait_for()
    composer.fill("仅在 A 中使用")
    if width < 600:
        page.locator(".mobile-menu").click()
    page.locator(".history-main").filter(has_text="合成会话 B").click()
    uploads[0].fulfill(
        json={
            "file": {"file_id": "a", "name": "demo.pdf", "status": "needs_confirmation"}
        }
    )
    page.wait_for_load_state("networkidle")
    assert (
        composer.input_value() == ""
        and page.locator(".file-chip,.preview-modal").count() == 0
    )
    resume = page.get_by_role("button", name="选择原附件并继续（2）")
    delay_files = True
    with page.expect_request(lambda r: r.url.endswith("/api/files")):
        resume.click()
    composer.fill("等待附件")
    composer.press("Enter")
    assert composer.input_value() == "等待附件" and len(requests) == 2
    delay_files = False
    pending_files.pop().fulfill(json={"files": reports})
    page.locator(".file-chip").get_by_text("B.pdf").wait_for()
    page.get_by_text("核对所选报告的日期与单位").click()
    page.locator(".comparison li").first.wait_for()
    compared = page.locator(".comparison").inner_text()
    assert compared.index("2025-01-01") < compared.index("2025-03-01")
    assert "2024-01-01" not in compared
    page.get_by_role("button", name="移除继续任务").click()
    assert page.locator(".file-chip").count() == 0
    resume.click()
    page.get_by_role("button", name="移除附件").first.click()
    assert page.locator(".skill-chip").count() == 0
    resume.click()
    page.locator(".file-chip").get_by_text("B.pdf").wait_for()
    composer.fill("补充目标")
    composer.press("Enter")
    page.wait_for_function("!document.querySelector('.skill-chip')")
    assert requests[-1]["file_ids"] == ["report-b", "report-c"], requests[-1]
    assert requests[-1]["skill_run_id"] == "run-b"
    assert requests[-1]["expected_revision"] == 3
    assert not errors, errors
    context.close()


if __name__ == "__main__":
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for width in (1250, 390):
            check(browser, width)
        browser.close()
