from nexus.schemas.os_tool import OsTool
from nexus.utils.json_loader import JsonLoader


def test_loads_bundled_os_tool_specs():
    tools = JsonLoader(model=OsTool, file_path="os.json").load()

    assert tools, "os.json should define at least one tool"
    names = {tool.function for tool in tools}
    assert {"list_directory", "read_file", "write_file"} <= names
