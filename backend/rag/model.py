"""LLM and embedding model adapters used by the retrieval subsystem."""

from langchain_core.language_models.llms import LLM
from langchain_core.callbacks.manager import CallbackManagerForLLMRun
from langchain_core.embeddings import Embeddings
from typing import Any, Dict, List, Optional
import os
from pydantic import BaseModel, model_validator
import loguru


class ZhipuLLM(LLM):
    """A custom chat model for ZhipuAI."""

    client: Any = None

    def __init__(self):
        super().__init__()
        print("Initializing model...")
        from zhipuai import ZhipuAI

        self.client = ZhipuAI(api_key=os.environ.get("ZHIPUAI_API_KEY"))
        print("Model initialization complete")

    def _call(
        self,
        prompt: str,
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> str:
        response = self.client.chat.completions.create(
            model="glm-4-flash",
            messages=[
                {"role": "user", "content": prompt},
            ],
        )
        return response.choices[0].message.content

    @property
    def _identifying_params(self) -> Dict[str, Any]:
        return {"model_name": "ZhipuAI"}

    @property
    def _llm_type(self) -> str:
        return "ZhipuAI"


class SiliconFlowLLM(LLM):
    """A custom chat model for SiliconFlow."""

    model_name: str = "Qwen/Qwen2.5-7B-Instruct"
    base_url: str = "https://api.siliconflow.cn/v1"
    token: Optional[str] = None
    client: Any = None

    def __init__(self):
        super().__init__()
        print("Initializing model...")
        from openai import OpenAI

        self.token = os.getenv("OPENAI_API_KEY")
        if not self.token:
            raise ValueError("OPENAI_API_KEY not found in environment variables")
        self.client = OpenAI(api_key=self.token, base_url=self.base_url)
        print("Model initialization complete")

    def _call(
        self,
        prompt: str,
        stop: Optional[List[str]] = None,
        run_manager: Optional[CallbackManagerForLLMRun] = None,
        **kwargs: Any,
    ) -> str:
        response = self.client.chat.completions.create(
            model=self.model_name,
            messages=[
                {
                    "role": "system",
                    "content": "你是严谨的中文健康咨询助手，只提供可追溯的健康信息与安全建议，不替代医生诊断。",
                },
                {"role": "user", "content": prompt},
            ],
            max_tokens=4096,
            temperature=0.7,
            response_format={"type": "text"},
        )
        return response.choices[0].message.content

    @property
    def _identifying_params(self) -> Dict[str, Any]:
        return {"model_name": self.model_name}

    @property
    def _llm_type(self) -> str:
        return "SiliconFlow"


class ZhipuAIEmbeddings(BaseModel, Embeddings):
    """ZhipuAI embedding model."""

    zhipuai_api_key: Optional[str] = None
    client: Any = None

    @model_validator(mode="before")
    @classmethod
    def validate_environment(cls, values: Dict) -> Dict:
        values = dict(values or {})
        values["zhipuai_api_key"] = values.get("zhipuai_api_key") or os.getenv(
            "ZHIPUAI_API_KEY"
        )

        if not values["zhipuai_api_key"]:
            raise ValueError("ZHIPUAI_API_KEY not found in environment variables")

        try:
            import zhipuai

            values["client"] = zhipuai.ZhipuAI(api_key=values["zhipuai_api_key"])
        except ImportError:
            raise ValueError(
                "ZhipuAI package not found, please install it with `pip install zhipuai`"
            )

        return values

    def _embed(self, text: str) -> List[float]:
        try:
            resp = self.client.embeddings.create(
                model="embedding-3",
                input=text,
            )
            return resp.data[0].embedding
        except Exception as e:
            loguru.logger.error(f"Error raised by inference endpoint: {e}")
            raise ValueError(f"Error raised by inference endpoint: {e}")

    def embed_query(self, text: str) -> List[float]:
        return self.embed_documents([text])[0]

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        vectors = []
        for offset in range(0, len(texts), 32):
            batch = texts[offset : offset + 32]
            response = self.client.embeddings.create(
                model=self.model_name, input=batch, encoding_format="float"
            )
            items = sorted(response.data, key=lambda item: item.index)
            if [item.index for item in items] != list(range(len(batch))):
                raise ValueError("Embedding response indices do not match input batch")
            vectors.extend(item.embedding for item in items)
        return vectors


class SiliconFlowEmbeddings(BaseModel, Embeddings):
    """SiliconFlow embedding model."""

    openai_api_key: Optional[str] = None
    model_name: str = "BAAI/bge-m3"
    client: Any = None

    @model_validator(mode="before")
    @classmethod
    def validate_environment(cls, values: Dict) -> Dict:
        values = dict(values or {})
        values["openai_api_key"] = values.get("openai_api_key") or os.getenv(
            "OPENAI_API_KEY"
        )

        if not values["openai_api_key"]:
            raise ValueError("OPENAI_API_KEY not found")

        try:
            from openai import OpenAI

            values["client"] = OpenAI(
                api_key=values["openai_api_key"],
                base_url="https://api.siliconflow.cn/v1",
            )
        except ImportError:
            raise ValueError(
                "OpenAI package not found, please install it with `pip install openai`"
            )

        return values

    def _embed(self, text: str) -> List[float]:
        try:
            response = self.client.embeddings.create(
                model=self.model_name, input=text, encoding_format="float"
            )
            return response.data[0].embedding
        except Exception as e:
            raise ValueError(f"Error raised by inference endpoint: {e}")

    def embed_query(self, text: str) -> List[float]:
        return self.embed_documents([text])[0]

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        vectors = []
        for offset in range(0, len(texts), 32):
            batch = texts[offset : offset + 32]
            response = self.client.embeddings.create(
                model=self.model_name, input=batch, encoding_format="float"
            )
            items = sorted(response.data, key=lambda item: item.index)
            if [item.index for item in items] != list(range(len(batch))):
                raise ValueError("Embedding response indices do not match input batch")
            vectors.extend(item.embedding for item in items)
        return vectors
