from typing import Literal
from .base import BaseTool


class GithubTool(BaseTool):
    tool: Literal["github"]
