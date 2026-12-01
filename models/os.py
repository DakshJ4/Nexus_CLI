from typing import Literal
from .base import BaseTool


class OsTool(BaseTool):
    tool: Literal["os"]
