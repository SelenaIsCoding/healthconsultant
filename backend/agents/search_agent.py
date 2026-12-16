"""Agent that formulates and executes evidence-search requests."""

import ast
import asyncio
import json
import os
import random
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Tuple

from dotenv import load_dotenv

load_dotenv()

from backend.agents.agent_llm import ZhipuApi as LLMApi
from backend.agents.react_agent import ReActAgent
from backend.core.logging import logger


class Searcher(ReActAgent):
    """Web search agent backed by a controlled ReAct tool workflow."""

    QUERY_PROMPT_TEMPLATE: str = """
    #Role:
    - 查询扩展小助手

    ## Goals:
    - 你的任务是对历史对话记录中的内容进行分析，并且生成合适数量的额外查询，以供搜索引擎查询。

    ## Constraints:
    - 直接返回单个列表（例如：["额外查询一","额外查询二","额外查询三"]），不需要回复其他任何内容！

    ## Input:
    - 历史对话记录：```{instruction}```
    - 用户目前所面对的场景: ```{scene}```
    """

    SELECT_PROMPT_TEMPLATE: str = """
    #Role:
    - 选取网页内容小助手

    ## Goals:
    - 你的任务是基于我所提供的查询列表，从中识别并筛选出哪一些网页的内容可能符合查询列表里的查询。

    ## Constraints:
    - 最多返回20个需要进一步查询的网页。
    - 结果：你只需要返回单个列表，用索引值代表需要进一步查询的网页（例如：["0","4","6"]），不需要回复其他任何内容！。

    ## Input:
    - 搜索引擎返回的内容：```{search_results}```
    - 查询列表: ```{extra_query}```
    """

    FILTER_PROMPT_TEMPLATE: str = """
    #Role:
    - 数据抽取小助手。

    ## Goals:
    - 你的任务是基于我所提供的查询列表，把重要的内容提取出来。

    ## Constraints:
    - 直接返回提取后的结果，不需要回复其他任何内容！。
    - 提取的信息不可以过于概括，反之需要包含所有相关的细节。

    ## Input:
    - 搜索引擎返回的内容：```{search_results}```
    - 查询列表: ```{extra_query}```
    """

    def __init__(self) -> None:
        super().__init__()
        self.register_tool(
            "expand_queries",
            self._expand_queries,
            "根据历史对话和医疗场景生成搜索查询列表。",
        )
        self.register_tool(
            "web_search",
            self._web_search,
            "调用搜索引擎获取候选网页摘要。",
        )
        self.register_tool(
            "select_results",
            self._select_results,
            "从候选网页中选择需要进一步抓取的网页索引。",
        )
        self.register_tool(
            "fetch_selected",
            self._fetch_selected,
            "抓取被选中网页的正文内容。",
        )
        self.register_tool(
            "filter_selected_results",
            self._filter_selected_results,
            "从网页正文中抽取与查询相关的关键信息。",
        )

    async def run(self, instruction: str, scene_label: str) -> dict:
        self.react_steps = []
        extra_query = await self.act(
            "expand_queries",
            {"instruction": instruction, "scene_label": scene_label},
            thought="先根据用户历史对话和当前医疗场景生成更适合检索的查询。",
        )
        search_results = await self.act(
            "web_search",
            {"queries": extra_query},
            thought="使用扩展查询进行搜索，获得候选网页摘要。",
        )
        filter_weblist = await self.act(
            "select_results",
            {"search_results": search_results, "extra_query": extra_query},
            thought="从候选网页中筛选更可能有价值的网页，减少无关抓取。",
        )
        search_results = await self.act(
            "fetch_selected",
            {"search_results": search_results, "filter_weblist": filter_weblist},
            thought="抓取筛选出的网页正文，为后续内容抽取提供观察结果。",
        )
        search_results = await self.act(
            "filter_selected_results",
            {"search_results": search_results, "extra_query": extra_query},
            thought="从网页正文中抽取与用户健康问题直接相关的细节。",
        )
        return {
            "extra_query": extra_query,
            "search_results": search_results,
            "filter_weblist": filter_weblist,
            "react_steps": self.export_react_steps(),
        }

    async def _expand_queries(self, instruction: str, scene_label: str) -> list:
        prompt = self.QUERY_PROMPT_TEMPLATE.format(
            instruction=instruction,
            scene=scene_label,
        )

        for _ in range(5):
            try:
                rsp = await LLMApi()._aask(prompt=prompt, temperature=1.00)
                cleaned = (
                    rsp.replace("```list", "")
                    .replace("```", "")
                    .replace("“", '"')
                    .replace("”", '"')
                    .replace("，", ",")
                    .strip()
                )
                extra_query = ast.literal_eval(cleaned)
                logger.info(f"搜索查询扩展结果：{extra_query}")
                return extra_query
            except Exception as exc:
                logger.warning(f"搜索查询扩展失败，准备重试: {exc}")
        raise Exception("Searcher agent failed to expand queries")

    async def _web_search(self, queries: list) -> dict:
        search_results = {}

        def search(query):
            for _ in range(5):
                try:
                    return self._parse_response(self._call_tavily(query))
                except Exception:
                    time.sleep(random.randint(2, 5))
            return {}

        logger.info(f"开始搜索{queries}")
        with ThreadPoolExecutor() as executor:
            future_to_query = {executor.submit(search, q): q for q in queries}
            for future in as_completed(future_to_query):
                try:
                    results = future.result()
                except Exception:
                    continue
                for result in results.values():
                    if result["url"] not in search_results:
                        search_results[result["url"]] = result
                    else:
                        search_results[result["url"]]["summ"] += f"\n{result['summ']}"

        return {idx: result for idx, result in enumerate(search_results.values())}

    def _call_tavily(self, query: str) -> dict:
        from tavily import TavilyClient

        api_key = os.getenv("TAVILY_API_KEY")
        if not api_key:
            raise ValueError("TAVILY_API_KEY not found")
        logger.info(f"Tavily 正在搜索 {query}")
        return TavilyClient(api_key=api_key).search(query, max_results=5)

    def _call_ddgs(self, query: str) -> list:
        from duckduckgo_search import DDGS

        logger.info(f"DuckDuckGo 正在搜索 {query}")
        return list(DDGS().text(query.strip("'"), max_results=15, safesearch="off"))

    def _parse_response(self, response) -> dict:
        raw_results = []
        filtered_results = {}
        count = 0

        if isinstance(response, dict) and "results" in response:
            for item in response["results"]:
                raw_results.append((item["url"], item["content"], item["title"]))
        else:
            for item in response:
                raw_results.append(
                    (
                        item["href"],
                        item["description"] if "description" in item else item["body"],
                        item["title"],
                    )
                )

        for url, snippet, title in raw_results:
            if all(
                domain not in url for domain in ["zhihu.com", "baidu.com", "sohu.com"]
            ) and not url.endswith(".pdf"):
                filtered_results[count] = {
                    "url": url,
                    "summ": json.dumps(snippet, ensure_ascii=False)[1:-1],
                    "title": title,
                }
                count += 1
                if count >= 20:
                    break
        return filtered_results

    async def _select_results(self, search_results: dict, extra_query: list) -> list:
        if not search_results:
            logger.warning("搜索结果为空，跳过网页筛选")
            return []

        prompt = self.SELECT_PROMPT_TEMPLATE.format(
            search_results=search_results,
            extra_query=extra_query,
        )
        for _ in range(5):
            try:
                rsp = await LLMApi()._aask(prompt=prompt, temperature=1.00)
                cleaned = (
                    rsp.replace("```list", "")
                    .replace("```", "")
                    .replace("“", '"')
                    .replace("”", '"')
                    .replace("，", ",")
                    .strip()
                )
                selected = ast.literal_eval(cleaned)
                filter_weblist = [int(item) for item in selected]
                logger.info(f"需要进一步抓取的网页：{filter_weblist}")
                return filter_weblist
            except Exception as exc:
                logger.warning(f"网页筛选失败，准备重试: {exc}")
        raise Exception("Searcher agent failed to select results")

    async def _fetch_selected(self, search_results: dict, filter_weblist: list) -> dict:
        def fetch(url: str) -> Tuple[bool, str]:
            import requests
            from bs4 import BeautifulSoup

            try:
                response = requests.get(url, timeout=20)
                response.raise_for_status()
            except requests.RequestException as exc:
                return False, str(exc)

            text = BeautifulSoup(response.content, "html.parser").get_text()
            cleaned_text = re.sub(r"\n+", "\n", text)
            if len(cleaned_text) <= 50:
                return False, "no valuable content"
            return True, cleaned_text

        with ThreadPoolExecutor() as executor:
            future_to_id = {
                executor.submit(fetch, search_results[select_id]["url"]): select_id
                for select_id in filter_weblist
                if select_id in search_results
            }
            for future in as_completed(future_to_id):
                select_id = future_to_id[future]
                try:
                    web_success, web_content = future.result()
                except Exception:
                    continue
                if web_success:
                    search_results[select_id]["content"] = web_content[:1024]
        return search_results

    async def _filter_selected_results(
        self, search_results: dict, extra_query: list
    ) -> dict:
        async def ask(result, extra_query):
            prompt = self.FILTER_PROMPT_TEMPLATE.format(
                search_results=result,
                extra_query=extra_query,
            )
            return await LLMApi()._aask(prompt=prompt, temperature=1.00)

        def run_ask(result, extra_query):
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                return loop.run_until_complete(ask(result, extra_query))
            finally:
                loop.close()

        with ThreadPoolExecutor() as executor:
            future_to_id = {
                executor.submit(run_ask, result["content"], extra_query): select_id
                for select_id, result in search_results.items()
                if "content" in result
            }
            for future in as_completed(future_to_id):
                select_id = future_to_id[future]
                try:
                    result = future.result()
                except Exception as exc:
                    logger.error(f"网页内容抽取 {select_id} 出错: {exc}")
                    continue
                search_results[select_id]["filtered_content"] = result
        return search_results
