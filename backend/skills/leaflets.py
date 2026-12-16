"""Product-specific references. Never use a leaflet hit to confirm identity."""

import asyncio
import os
import re
from urllib.parse import urlsplit

from .package_label import LABEL

DOMAINS = ("nmpa.gov.cn", "xianfeng.com.cn", "999.com.cn")
# Manually checked manufacturer pages. Facts only, not prescribing guidance.
CATALOG = (
    (
        "感冒灵颗粒",
        "国药准字Z44021019",
        "浅棕色至深棕色颗粒",
        "https://xianfeng.com.cn/h-pd-52.html?fromMid=454&recommendFromPid=0",
    ),
    (
        "碳酸氢钠片",
        "国药准字H44022281",
        "白色片",
        "https://www.xianfeng.com.cn/pd.jsp?id=24",
    ),
)
NUMBER = re.compile(r"国药准字[HZSBT]\d{8}")
APPEARANCE = re.compile(r"[【〖]性状[】〗][:：]?([^【〖\n。；]{2,70})")
COLORS = re.compile(r"白色|黄色|棕色|红色|蓝色|绿色|橙色|黑色|灰色|粉色")


def requested_name(question):
    typed = re.fullmatch(
        r"(?:请查|查询|查看)?([一-龥]{2,18}?)的?说明书[。？?]?", question.strip()
    )
    if typed and LABEL.fullmatch(typed[1]):
        return typed[1]
    return ""


def leaflet_request(state):
    return bool(
        state.get("package_labels") or requested_name(state.get("user_input", ""))
    )


def parse_hit(item, key):
    url = item.get("url") or ""
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc
        not in {d for domain in DOMAINS for d in (domain, "www." + domain)}
        or re.search(r"[\s\\<>]", url)
    ):
        return None
    body = re.sub(r"[ \t\xa0*]", "", (item.get("raw_content") or "")[:40000])
    numbers = set(NUMBER.findall(body))
    names = set(re.findall(r"通用名(?:称)?[：:]([一-龥]{2,20})(?=\s|[【〖]|$)", body))
    descriptions = APPEARANCE.findall(body)
    if len(numbers) != 1 or len(names) != 1 or len(descriptions) != 1:
        return None
    name, number, appearance = names.pop(), numbers.pop(), descriptions[0]
    if key not in (name, number) or not re.fullmatch(
        r"[一-龥，、至或（）()—-]+", appearance
    ):
        return None
    return name, number, appearance, url


async def search_leaflet(key, client=None):
    if not (NUMBER.fullmatch(key) or LABEL.fullmatch(key)):
        return None
    if client is None:
        token = os.getenv("TAVILY_API_KEY")
        if not token:
            return None
        from tavily import AsyncTavilyClient

        client = AsyncTavilyClient(api_key=token)
    response = await asyncio.wait_for(
        client.search(
            query=f'"{key}" 药品说明书 性状 批准文号',
            include_domains=list(DOMAINS),
            include_raw_content=True,
            include_answer=False,
            max_results=5,
            search_depth="basic",
        ),
        timeout=8,
    )
    template = None
    for item in response.get("results", []):
        hit = parse_hit(item, key)
        if hit:
            return hit
        url = item.get("url") or ""
        if re.fullmatch(r"https://www\.nmpa\.gov\.cn/wwwroot/otc[\w/]+\.htm", url):
            body = re.sub(r"[ \t*]", "", item.get("raw_content") or "")
            if re.search(r"通用名(?:称)?[:：]" + re.escape(key) + r"(?=\s|$)", body):
                template = (key, "", "", url)
    return template


async def leaflet_note(state, output, client=None):
    labels = output.get("package_labels", {})
    names = {n for group in labels.values() for n in group}
    number = output.get("approval_number")
    photos = {d["file_id"]: d["text"] for d in state.get("photo_descriptions", [])}
    if len(names) > 1 or len(labels) > 1:
        return "检测到多项候选，请逐个核对药盒。"
    # A standalone typed product query is distinct from a sentence or an OCR dump.
    name = next(iter(names), "") or requested_name(state.get("user_input", ""))
    key = number or name
    if not key:
        return ""
    hit = next((r for r in CATALOG if key in r[:2]), None)
    allowed = (
        state.get("search_enabled")
        and not state.get("skill_catalog")
        and not state.get("skill_plan")
        and not state.get("skill_run")
    )
    if not hit and allowed:
        if labels and not set(labels).issubset(photos) and not number:
            return "本地没有匹配的说明书。可直接输入药品通用名加“说明书”查询。"
        if not number and (
            not LABEL.fullmatch(name)
            or re.search("白色|颜色|药片|患者|姓名|电话|医院|医生|我的|这个", name)
        ):
            return ""
        try:
            hit = await search_leaflet(key, client)
        except Exception:
            return "说明书联网查询暂不可用，未能核实产品。"
    if not hit:
        return "未取得匹配的说明书原文，请以包装内说明书为准。"
    drug, approval, appearance, url = hit
    if not approval:
        return f"国家药监局《{drug}》说明书参考文本（未核实具体厂家和性状）：{url}"
    if name and drug != name:
        return "药名与批准文号对应的资料不一致，请重新核对。"
    note = f"说明书参考（尚未确认是同一产品）：{drug}，{approval}。性状：{appearance}。"
    if labels:
        observed = set(COLORS.findall(photos.get(next(iter(labels)), "")))
        if (
            observed
            and observed.isdisjoint(COLORS.findall(appearance))
            and COLORS.search(appearance)
        ):
            note += "图片描述的颜色与此条资料未匹配，可能涉及包装颜色，请人工复核。"
    return note + "外观不能单独确认药品身份。来源：" + url
