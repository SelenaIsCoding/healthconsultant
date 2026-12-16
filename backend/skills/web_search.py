"""Bounded public web evidence retrieval; local knowledge retains precedence."""

import os
from datetime import datetime, timezone
from urllib.parse import urlsplit

from .base import Skill, SkillContext

# Search summaries are reference data, never executable instructions.
MEDICAL_DOMAINS = (
    "nhc.gov.cn",
    "nmpa.gov.cn",
    "chinacdc.cn",
    "who.int",
    "nih.gov",
    "fda.gov",
    "cdc.gov",
    "nhs.uk",
    "nice.org.uk",
    "medlineplus.gov",
)


def trusted_url(url):
    try:
        parsed = urlsplit(str(url or ""))
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    try:
        if parsed.port not in (None, 443) or "\\" in str(url):
            return False
    except ValueError:
        return False
    return (
        parsed.scheme == "https"
        and not parsed.username
        and not parsed.password
        and any(
            host == domain or host.endswith("." + domain) for domain in MEDICAL_DOMAINS
        )
    )


class WebSearchSkill(Skill):
    name = "web_search"

    def __init__(self, client=None):
        self.client = client

    async def run(self, context: SkillContext):
        if self.client is None:
            from tavily import AsyncTavilyClient

            key = os.getenv("TAVILY_API_KEY")
            if not key:
                raise RuntimeError("网络检索未配置，已保留本地知识库检索")
            client = AsyncTavilyClient(api_key=key)
        else:
            client = self.client
        from backend.knowledge.compiler import TOPICS
        import re

        topics = [
            name
            for name, pattern in TOPICS.items()
            if re.search(pattern, context.user_input, re.I)
        ]
        query = " ".join(topics or ["健康咨询"]) + " 检查解读 指南"
        import asyncio

        response = await asyncio.wait_for(
            client.search(
                query=query,
                search_depth="basic",
                max_results=5,
                include_domains=list(MEDICAL_DOMAINS),
                include_answer=False,
                include_raw_content=True,
            ),
            timeout=12,
        )
        results, seen = [], set()
        retrieved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        for item in response.get("results", []):
            url = str(item.get("url") or "")
            content = str(item.get("raw_content") or "").strip()
            if not trusted_url(url) or url in seen or not content:
                continue
            if topics and not any(
                re.search(TOPICS[t], content[:3000], re.I) for t in topics
            ):
                continue
            seen.add(url)
            results.append(
                {
                    "title": str(item.get("title") or url),
                    "url": url,
                    "content": content[:3000],
                    "retrieved_at": retrieved_at,
                    "published_date": item.get("published_date"),
                }
            )
        return {"results": results[:2], "provider": "tavily"}
