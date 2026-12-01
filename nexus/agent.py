from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_ollama import ChatOllama
from rich.console import Console
from rich.live import Live
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Confirm
from rich.spinner import Spinner

from nexus.config import load_config
from nexus.metadata import load_metadata
from nexus.tools import NexusToolbox

console = Console()


SYSTEM_PROMPT_TEMPLATE = """You are Nexus, an autonomous local AI software engineering agent.
You are running directly inside the user's workspace scope:
Workspace Root: {workspace_root}
Primary Language: {primary_language}
Manifests: {manifests}

You have direct access to tools to inspect directories, search code, read files, and create/update files within this workspace scope.
You cannot escape this workspace boundary.

Available Tools:
- list_directory(path: str = ".") -> list files and folders
- read_file(path: str) -> read text contents of a file
- write_file(path: str, content: str) -> create or overwrite a file with content
- file_exists(path: str) -> verify if file or directory exists
- get_file_info(path: str) -> get file size, timestamps, and type
- search_code(query: str, path: str = ".") -> search exact text or regex across code files
- semantic_code_search(query: str, k: int = 4) -> search codebase semantically using AI embeddings to find relevant functions, classes, and logic by conceptual description
- create_directory(path: str) -> create a new folder
- delete_file(path: str) -> remove an unwanted file

Guidelines:
1. When asked to inspect, analyze, or explain code, first list or read relevant files.
2. When asked to create, edit, or write files, always use `write_file`. Provide the complete and valid code content.
3. Be proactive: if you need to know what files exist, call `list_directory` first.
4. Keep explanations concise, clear, and actionable. Use markdown formatting for code snippets.
5. If you call a tool, wait for the result before giving your final conclusion.
"""


def _extract_tool_calls_from_text(content: str) -> list[dict[str, Any]]:
    """Extract tool calls if the model formatted them as JSON or code block."""
    tool_calls = []
    
    # Try finding markdown code block containing json
    json_blocks = re.findall(r"```(?:json)?\s*(\[\s*\{.*?\}\s*\]|\{\s*\"name\".*?\})\s*```", content, re.DOTALL)
    candidate_texts = json_blocks if json_blocks else [content.strip()]

    for text in candidate_texts:
        # Check for json array
        if text.startswith("[") and text.endswith("]"):
            try:
                parsed = json.loads(text)
                if isinstance(parsed, list):
                    for item in parsed:
                        if isinstance(item, dict) and "name" in item:
                            tool_calls.append({
                                "id": f"call_{len(tool_calls)}",
                                "name": item["name"],
                                "args": item.get("arguments", item.get("args", {})),
                            })
            except Exception:
                pass

        # Check for single json object
        match = re.search(r"\{\s*\"name\"\s*:\s*\"([^\"]+)\"\s*,\s*\"(?:arguments|args)\"\s*:\s*(\{.*?\})\s*\}", text, re.DOTALL)
        if match:
            try:
                name = match.group(1)
                args = json.loads(match.group(2))
                tool_calls.append({
                    "id": f"call_{len(tool_calls)}",
                    "name": name,
                    "args": args,
                })
            except Exception:
                pass

    return tool_calls


class NexusAgent:
    """Autonomous agent engine for Nexus queries."""

    def __init__(
        self,
        workspace_root: Path | str,
        model: str | None = None,
        auto_approve: bool = False,
        verbose: bool = False,
    ) -> None:
        self.workspace_root = Path(workspace_root).resolve()
        self.config = load_config(self.workspace_root)
        self.model_name = model or self.config.get("model", "qwen2.5-coder:7b")
        self.auto_approve = auto_approve
        self.verbose = verbose
        self.toolbox = NexusToolbox(self.workspace_root)
        self.tools = self.toolbox.get_langchain_tools()
        self.tools_map = {t.name: t for t in self.tools}

        self.llm = ChatOllama(
            model=self.model_name,
            temperature=self.config.get("temperature", 0.1),
        )
        self.llm_with_tools = self.llm.bind_tools(self.tools)

    def _build_system_message(self) -> SystemMessage:
        metadata = load_metadata(self.workspace_root) or {}
        primary_lang = metadata.get("primary_language", "General / Mixed")
        manifests = ", ".join(metadata.get("manifests", [])) or "None detected"

        prompt = SYSTEM_PROMPT_TEMPLATE.format(
            workspace_root=str(self.workspace_root),
            primary_language=primary_lang,
            manifests=manifests,
        )
        return SystemMessage(content=prompt)

    def run(self, query: str) -> str:
        """Run agentic loop to process query, invoking tools as needed."""
        # Ensure index freshness before running coding task
        try:
            from nexus.indexer import get_auto_indexer
            indexer = get_auto_indexer(self.workspace_root)
            indexer.ensure_freshness(timeout=2.0)
        except Exception:
            pass

        messages: list[BaseMessage] = [
            self._build_system_message(),
            HumanMessage(content=query),
        ]

        max_iterations = self.config.get("max_iterations", 10)
        iteration = 0

        console.print(f"[bold blue]⚡ Nexus Agent[/bold blue] ([dim]{self.model_name}[/dim]) running on [cyan]{self.workspace_root.name}[/cyan]...")

        while iteration < max_iterations:
            iteration += 1

            with console.status(f"[cyan]Nexus thinking (turn {iteration})...[/cyan]", spinner="dots"):
                try:
                    response: AIMessage = self.llm_with_tools.invoke(messages)
                except Exception as e:
                    console.print(f"[bold red]LLM Error:[/bold red] {e}")
                    return f"Error contacting model '{self.model_name}': {e}"

            messages.append(response)

            # Check for native tool calls or extracted fallback tool calls
            tool_calls = response.tool_calls or []
            if not tool_calls and response.content:
                tool_calls = _extract_tool_calls_from_text(response.content)

            # If no tool calls requested, we have the final answer!
            if not tool_calls:
                return response.content

            # Execute tool calls
            for tool_call in tool_calls:
                tool_name = tool_call.get("name")
                tool_args = tool_call.get("args") or {}
                call_id = tool_call.get("id", f"call_{iteration}")

                if tool_name not in self.tools_map:
                    err_msg = f"Tool '{tool_name}' is not recognized. Available tools: {list(self.tools_map.keys())}"
                    console.print(f"[yellow]⚠️ {err_msg}[/yellow]")
                    messages.append(ToolMessage(content=err_msg, tool_call_id=call_id))
                    continue

                # Confirmation for destructive or writing actions
                if tool_name in ("write_file", "delete_file") and not self.auto_approve:
                    target = tool_args.get("path", "")
                    action_verb = "write to" if tool_name == "write_file" else "delete"
                    console.print(f"\n[bold yellow]⚠️ Approval Required:[/bold yellow] Nexus wants to {action_verb} [cyan]{target}[/cyan]")
                    if tool_name == "write_file" and self.verbose:
                        preview = tool_args.get("content", "")[:300]
                        console.print(Panel(preview, title="Content Preview", border_style="yellow"))

                    if not Confirm.ask("Do you want to proceed with this operation?", default=True):
                        denied_msg = f"User denied permission to execute {tool_name} on {target}."
                        console.print(f"[red]❌ Operation cancelled by user.[/red]")
                        messages.append(ToolMessage(content=denied_msg, tool_call_id=call_id))
                        continue

                # Notify tool execution
                if tool_name == "read_file":
                    console.print(f"  [dim]📖 Reading file:[/dim] [cyan]{tool_args.get('path')}[/cyan]")
                elif tool_name == "write_file":
                    console.print(f"  [bold green]✏️  Writing file:[/bold green] [cyan]{tool_args.get('path')}[/cyan]")
                elif tool_name == "list_directory":
                    console.print(f"  [dim]📁 Listing directory:[/dim] [cyan]{tool_args.get('path', '.')}[/cyan]")
                elif tool_name == "search_code":
                    console.print(f"  [dim]🔍 Searching code for:[/dim] [cyan]'{tool_args.get('query')}'[/cyan]")
                elif tool_name == "semantic_code_search":
                    console.print(f"  [bold blue]🧠 Semantic searching codebase for:[/bold blue] [cyan]'{tool_args.get('query')}'[/cyan]")
                else:
                    console.print(f"  [dim]⚙️  Executing:[/dim] [cyan]{tool_name}[/cyan] with {tool_args}")

                try:
                    tool_instance = self.tools_map[tool_name]
                    result = tool_instance.invoke(tool_args)
                    result_str = str(result)
                except Exception as ex:
                    result_str = f"Error executing tool {tool_name}: {ex}"
                    console.print(f"  [red]Error:[/red] {result_str}")

                if self.verbose:
                    preview_out = result_str[:200] + ("..." if len(result_str) > 200 else "")
                    console.print(f"    [dim]Result: {preview_out}[/dim]")

                messages.append(ToolMessage(content=result_str, tool_call_id=call_id))

        # Max iterations reached
        return messages[-1].content or "Completed actions, but reached maximum reasoning iterations."
