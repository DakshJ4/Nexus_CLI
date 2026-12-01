from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_ollama import ChatOllama
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.tree import Tree

from nexus.config import load_config
from nexus.metadata import IGNORE_DIRS, IGNORE_EXTENSIONS
from tools.os_tools import OSFunctions

console = Console()


def _build_directory_tree(dir_path: Path, max_depth: int = 2) -> Tree:
    tree = Tree(f"[bold cyan]📁 {dir_path.name}[/bold cyan]")

    def add_children(parent_tree: Tree, current_path: Path, depth: int):
        if depth > max_depth:
            return
        try:
            entries = sorted(current_path.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
            for entry in entries:
                if entry.name in IGNORE_DIRS or entry.suffix in IGNORE_EXTENSIONS:
                    continue
                if entry.is_dir():
                    branch = parent_tree.add(f"[bold blue]📁 {entry.name}/[/bold blue]")
                    add_children(branch, entry, depth + 1)
                else:
                    size_kb = entry.stat().st_size / 1024
                    parent_tree.add(f"[dim]📄 {entry.name}[/dim] [dim italic]({size_kb:.1f} KB)[/dim italic]")
        except PermissionError:
            parent_tree.add("[red](permission denied)[/red]")

    add_children(tree, dir_path, 1)
    return tree


def explain_target(
    workspace_root: Path | str,
    target_path: str,
    model: str | None = None,
) -> None:
    """Explain a folder or file within the workspace scope."""
    root = Path(workspace_root).resolve()
    config = load_config(root)
    model_name = model or config.get("model", "qwen2.5-coder:7b")

    os_funcs = OSFunctions(allowed_root=root)

    try:
        exists_info = os_funcs.file_exists(target_path)
    except PermissionError as e:
        console.print(f"[bold red]Scope Error:[/bold red] {e}")
        return

    if not exists_info["exists"]:
        console.print(f"[bold red]Not Found:[/bold red] Path '{target_path}' does not exist inside workspace [cyan]{root}[/cyan]")
        return

    target = Path(exists_info["path"])
    rel_path = target.relative_to(root)
    target_type = exists_info["type"]

    llm = ChatOllama(model=model_name, temperature=0.1)

    if target_type == "directory":
        _explain_directory(root, target, rel_path, llm, model_name)
    else:
        _explain_file(root, target, rel_path, llm, model_name)


def _explain_directory(
    root: Path,
    target: Path,
    rel_path: Path,
    llm: ChatOllama,
    model_name: str,
) -> None:
    console.print(f"\n[bold blue]🔍 Explaining Folder:[/bold blue] [cyan]{rel_path}[/cyan]\n")

    # Render visual tree
    tree = _build_directory_tree(target)
    console.print(Panel(tree, title="Directory Structure", border_style="blue"))

    # Inspect files inside
    collected_files = []
    file_snippets = []

    for dirpath, dirnames, filenames in os.walk(target):
        dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS]
        for filename in filenames:
            f_path = Path(dirpath) / filename
            if f_path.suffix in IGNORE_EXTENSIONS:
                continue
            collected_files.append(f_path.relative_to(root))

            # Pick sample content from key files
            if len(file_snippets) < 6:
                try:
                    content = f_path.read_text(encoding="utf-8", errors="ignore")
                    snippet = content[:1500]
                    file_snippets.append(f"--- File: {f_path.relative_to(root)} ---\n{snippet}")
                except Exception:
                    pass

    files_list_str = "\n".join(f"- {p}" for p in collected_files[:30])
    snippets_str = "\n\n".join(file_snippets)

    system_msg = SystemMessage(
        content="You are an expert software architect. Analyze and explain the provided folder structure, its purpose, components, and responsibilities within the project."
    )

    user_prompt = f"""Please explain the folder '{rel_path}' located in project '{root.name}'.

Files contained in this folder:
{files_list_str}

Key file previews:
{snippets_str}

Provide a structured, professional markdown explanation:
1. **Purpose & Responsibility**: What this folder does and its role in the overall architecture.
2. **Key Modules & Components**: Breakdown of the main files and what each one is responsible for.
3. **Data & Control Flow**: How these components interact with each other and the rest of the application.
"""

    with console.status(f"[cyan]Analyzing folder with {model_name}...[/cyan]", spinner="dots"):
        response = llm.invoke([system_msg, HumanMessage(content=user_prompt)])

    console.print("\n")
    console.print(Markdown(response.content))


def _explain_file(
    root: Path,
    target: Path,
    rel_path: Path,
    llm: ChatOllama,
    model_name: str,
) -> None:
    console.print(f"\n[bold blue]🔍 Explaining File:[/bold blue] [cyan]{rel_path}[/cyan]\n")

    try:
        content = target.read_text(encoding="utf-8", errors="ignore")
    except Exception as e:
        console.print(f"[bold red]Error reading file:[/bold red] {e}")
        return

    stat = target.stat()
    file_info = f"Size: {stat.st_size} bytes | Lines: {len(content.splitlines())}"
    console.print(f"[dim]{file_info}[/dim]\n")

    # Limit snippet to ~12000 chars to fit context window smoothly
    snippet = content[:12000]
    if len(content) > 12000:
        snippet += "\n... [truncated for length] ..."

    system_msg = SystemMessage(
        content="You are an expert code analyst. Explain the code clearly and thoroughly."
    )

    user_prompt = f"""Please explain the file '{rel_path}' from project '{root.name}'.

File Content:
```
{snippet}
```

Provide a structured markdown explanation:
1. **Overview**: What this file does and its primary responsibility.
2. **Key Classes, Functions & Exports**: What each function/class does.
3. **Dependencies**: What it imports and relies on.
4. **Key Logic / How It Works**: Important implementation details.
"""

    with console.status(f"[cyan]Analyzing file with {model_name}...[/cyan]", spinner="dots"):
        response = llm.invoke([system_msg, HumanMessage(content=user_prompt)])

    console.print(Markdown(response.content))
