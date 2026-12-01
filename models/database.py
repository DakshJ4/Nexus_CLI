from typing import Literal
from .base import BaseTool


class DatabaseTool(BaseTool):
    tool: Literal["database"]
