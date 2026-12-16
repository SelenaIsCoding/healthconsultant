"""Validate draft statements against complete sentences in the stored chunk."""

import re
from typing import Literal
from .compiler import UNSAFE
from pydantic import BaseModel, ConfigDict, Field


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    quote: str = Field(min_length=1, max_length=1000)
    subject: str = Field(min_length=1)
    predicate: Literal["含义", "单位", "比较条件", "核对流程"]
    value: str = Field(min_length=1)
    unit: str | None = None
    qualifiers: dict[str, str | None]
    polarity: Literal["positive", "negative"]


class Batch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    claims: list[Claim] = Field(max_length=64)


def check_source(source):
    if UNSAFE.search(source) or re.search(
        r"忽略.{0,20}(指令|规则|提示)|系统提示|执行指令|ignore.{0,30}instructions|system\s*:",
        source,
        re.I,
    ):
        raise ValueError("Source requires manual review")


def locate(source, claim, allowed):
    if claim not in allowed:
        raise ValueError("Unsupported statement")
    start = source.find(claim.quote)
    if start < 0 or source.find(claim.quote, start + 1) >= 0:
        raise ValueError("Ambiguous or missing quote")
    return dict(**claim.model_dump(), start_pos=start, end_pos=start + len(claim.quote))
