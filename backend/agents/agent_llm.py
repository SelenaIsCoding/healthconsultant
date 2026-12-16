"""Unified asynchronous and synchronous client wrappers for configured LLMs."""

import os
import asyncio


class ZhipuApi:
    """Async-style wrapper for ZhipuAI chat completions."""

    def __init__(self, client=None):
        from zhipuai import ZhipuAI

        self.client = client or ZhipuAI(api_key=os.environ["ZHIPUAI_API_KEY"])

    async def _aask(
        self,
        prompt,
        stream=False,
        model="glm-4-flash",
        top_p=0.7,
        temperature=0.95,
    ):
        messages = [{"role": "user", "content": prompt}]
        response = await asyncio.to_thread(
            self.client.chat.completions.create,
            model=model,
            messages=messages,
            top_p=top_p,
            temperature=temperature,
            stream=stream,
        )
        return response.choices[0].message.content


class OpenaiApi:
    """OpenAI-compatible async-style chat wrapper."""

    def __init__(self, client=None):
        from openai import OpenAI

        self.client = client or OpenAI(
            api_key=os.environ["OPENAI_API_KEY"],
            base_url=os.environ["OPENAI_API_BASE"],
        )

    async def _aask(
        self,
        prompt,
        stream=False,
        model=None,
        top_p=0.7,
        temperature=0.95,
        system_prompt=None,
    ):
        model = model or os.environ["OPENAI_API_MODEL"]
        messages = (
            [{"role": "system", "content": system_prompt}] if system_prompt else []
        ) + [{"role": "user", "content": prompt}]
        response = await asyncio.to_thread(
            self.client.chat.completions.create,
            model=model,
            messages=messages,
            max_tokens=4096,
            top_p=top_p,
            temperature=temperature,
            stream=stream,
        )
        return response.choices[0].message.content
