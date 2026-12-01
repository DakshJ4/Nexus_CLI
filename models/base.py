from pydantic import BaseModel, ConfigDict


class ToolArgument(BaseModel):
    name: str
    type: str
    required: bool
    description: str


class BaseTool(BaseModel):
    model_config = ConfigDict(extra="forbid")

    function: str
    description: str
    use_when: list[str]
    arguments: list[ToolArgument]
    returns: str
    examples: list[str]
    safety: list[str]
