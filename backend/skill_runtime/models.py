from pathlib import Path
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

Tool = Literal[
    "rag_retrieval", "report_reader", "medicine_reader", "web_search", "mental_support"
]


class Manifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    name: str = Field(pattern=r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$", max_length=64)
    display_name: str = Field(min_length=1, max_length=48)
    description: str = Field(min_length=1, max_length=400)
    version: str = Field(pattern=r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
    invocation: Literal["both", "explicit"]
    tools: tuple[Tool, ...] = ()
    children: tuple[str, ...] = ()
    resources: tuple[str, ...] = ()

    @model_validator(mode="after")
    def distinct(self):
        for items in (self.tools, self.children, self.resources):
            if len(set(items)) != len(items):
                raise ValueError("duplicate reference")
        return self


class Entry(Manifest):
    directory: Path
    hashes: tuple[str, ...]
    digest: str

    def public(self):
        return dict(
            skill_id="official/" + self.name,
            origin="official",
            **self.model_dump(
                include={"name", "display_name", "description", "version", "invocation"}
            )
        )
