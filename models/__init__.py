from typing import Annotated, Union
from pydantic import Field, BaseModel

from .base import BaseTool, ToolArgument
from .os import OsTool
from .github import GithubTool
from .database import DatabaseTool


ToolDefinition = Annotated[
    Union[
        OsTool,
        GithubTool,
        DatabaseTool
    ],
    Field(discriminator="tool")
]


class ToolConfig(BaseModel):
    version: str
    domain: str
    tools: list[ToolDefinition]
