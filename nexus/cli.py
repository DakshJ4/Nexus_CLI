from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table

from nexus import __version__
from nexus.config import (
    CONFIG_FILE_NAME,
    NEXUS_DIR_NAME,
    find_workspace_root,
    is_nexus_initialized,
    load_config,
    save_config,
)
from nexus.metadata import collect_project_metadata, load_metadata, save_metadata

app = typer.Typer(
    name="nexus",
    help="Nexus CLI - Autonomous Local AI Developer & Workspace Agent",
    add_completion=False,
)
console = Console()


def version_callback(value: bool):
    if value:
        console.print(f"[bold blue]Nexus CLI[/bold blue] version [cyan]{__version__}[/cyan]")
        raise typer.Exit()


@app.callback()
def main(
    version: Optional[bool] = typer.Option(
        None,
        "--version",
        "-V",
        help="Show Nexus CLI version and exit.",
        callback=version_callback,
        is_eager=True,
    ),
):
    """Nexus CLI: Autonomous local AI developer assistant."""
    pass


@app.command("init")
def init(
    path: Optional[str] = typer.Argument(
        ".",
        help="Root directory to register as the project scope (defaults to current directory).",
    ),
    model: str = typer.Option(
        "qwen2.5-coder:7b",
        "--model",
        "-m",
        help="Ollama model to use for agent queries.",
    ),
    embedding_model: str = typer.Option(
        "mxbai-embed-large:latest",
        "--embedding-model",
        "-e",
        help="Embedding model for vector search and indexing.",
    ),
):
    """Register the root directory as workspace scope and collect project metadata."""
    target_path = Path(path).expanduser().resolve()

    if not target_path.exists():
        console.print(f"[bold red]Error:[/bold red] Target directory does not exist: {target_path}")
        raise typer.Exit(code=1)

    if not target_path.is_dir():
        console.print(f"[bold red]Error:[/bold red] Target path is not a directory: {target_path}")
        raise typer.Exit(code=1)

    console.print(f"\n[bold blue]🚀 Initializing Nexus Workspace Scope...[/bold blue]")
    console.print(f"[dim]Registering scope root: {target_path}[/dim]")

    with console.status("[cyan]Scanning workspace and gathering metadata...[/cyan]", spinner="dots"):
        metadata = collect_project_metadata(target_path)
        save_metadata(target_path, metadata)
        config_path = save_config(
            target_path,
            {
                "model": model,
                "embedding_model": embedding_model,
                "project_name": target_path.name,
            },
        )

    # Initialize AutoIndexer subsystem
    indexer_status = "Available"
    try:
        from nexus.indexer import get_auto_indexer
        with console.status("[cyan]Initializing Auto-Indexer & scanning codebase...[/cyan]", spinner="dots"):
            indexer = get_auto_indexer(target_path, embedding_model=embedding_model)
            status_obj = indexer.get_status()
            indexer_status = f"Active ({status_obj.total_discovered_files} files tracked, watcher running)"
    except Exception as e:
        indexer_status = f"Initialized (Auto-Indexer setup notice: {e})"

    # Display pretty summary table
    table = Table(title="Nexus Workspace Scope Registered", border_style="blue", show_header=False)
    table.add_column("Property", style="bold cyan", width=22)
    table.add_column("Value", style="white")

    table.add_row("Root Scope", str(target_path))
    table.add_row("Project Name", metadata["project_name"])
    table.add_row("Primary Language", metadata["primary_language"])

    # Languages breakdown string
    langs_str = ", ".join(f"{k} ({v}%)" for k, v in metadata["language_percentages"].items()) or "None"
    table.add_row("Languages", langs_str)

    stats = metadata["stats"]
    table.add_row("Files & Dirs", f"{stats['total_files']} files across {stats['total_directories']} directories ({stats['formatted_size']})")

    manifests_str = ", ".join(metadata["manifests"]) or "None detected"
    table.add_row("Manifests", manifests_str)

    git_info = metadata.get("git", {})
    if git_info.get("is_git_repo"):
        git_str = f"Branch: {git_info.get('branch', 'unknown')} (Commit: {git_info.get('commit', '')})"
        if git_info.get("has_uncommitted_changes"):
            git_str += " [yellow]*dirty*[/yellow]"
        table.add_row("Git Repository", git_str)

    table.add_row("Agent LLM", model)
    table.add_row("Embedding Model", embedding_model)
    table.add_row("Config Saved", str(config_path.relative_to(target_path)))
    table.add_row("Codebase Indexer", indexer_status)

    console.print(table)
    console.print(
        Panel(
            "[bold green]✔ Nexus is ready to assist you![/bold green]\n\n"
            "Try running:\n"
            f"  [cyan]nexus query \"explain project architecture\"[/cyan]\n"
            f"  [cyan]nexus explain rag[/cyan]\n"
            f"  [cyan]nexus query \"create a script that lists all tools\"[/cyan]\n"
            f"  [cyan]nexus chat[/cyan]",
            border_style="green",
            title="Next Steps",
        )
    )


@app.command("query")
def query(
    prompt: Optional[str] = typer.Argument(
        None,
        help="Query or command for Nexus agent to execute.",
    ),
    model: Optional[str] = typer.Option(
        None,
        "--model",
        "-m",
        help="Override the LLM model for this query.",
    ),
    yes: bool = typer.Option(
        False,
        "--yes",
        "-y",
        help="Auto-approve file creation or modifications without prompting.",
    ),
    verbose: bool = typer.Option(
        False,
        "--verbose",
        "-v",
        help="Show detailed tool call payloads and reasoning.",
    ),
):
    """Execute an agentic query (inspect code, explain, write or edit files)."""
    workspace_root = find_workspace_root()

    if not is_nexus_initialized(workspace_root):
        console.print(f"[yellow]⚠️  Notice:[/yellow] Workspace at [cyan]{workspace_root}[/cyan] is not initialized with [bold]nexus init[/bold].")
        console.print(f"[dim]Registering {workspace_root} as active scope automatically...[/dim]")
        save_config(workspace_root)
        save_metadata(workspace_root, collect_project_metadata(workspace_root))

    if not prompt:
        prompt = Prompt.ask("\n[bold cyan]Nexus Prompt[/bold cyan]")
        if not prompt or not prompt.strip():
            console.print("[dim]Empty prompt. Exiting.[/dim]")
            raise typer.Exit()

    from nexus.agent import NexusAgent

    agent = NexusAgent(
        workspace_root=workspace_root,
        model=model,
        auto_approve=yes,
        verbose=verbose,
    )

    console.print(Panel(f"[bold white]{prompt}[/bold white]", title="Query", border_style="cyan"))

    response = agent.run(prompt)

    console.print("\n[bold green]━━━ Response ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━[/bold green]\n")
    console.print(Markdown(response))
    console.print("\n[bold green]━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━[/bold green]\n")


@app.command("explain")
def explain(
    target: str = typer.Argument(
        ...,
        help="Folder or file path to explain (e.g. 'rag', 'models/base.py', or '.').",
    ),
    model: Optional[str] = typer.Option(
        None,
        "--model",
        "-m",
        help="Override the LLM model for the explanation.",
    ),
):
    """Explain a folder's architecture or a file's implementation."""
    workspace_root = find_workspace_root()

    if not is_nexus_initialized(workspace_root):
        console.print(f"[dim]Auto-registering {workspace_root} as scope...[/dim]")
        save_config(workspace_root)

    from nexus.explain import explain_target

    explain_target(workspace_root=workspace_root, target_path=target, model=model)


@app.command("info")
def info():
    """Display information about the registered workspace scope and metadata."""
    workspace_root = find_workspace_root()
    config = load_config(workspace_root)
    metadata = load_metadata(workspace_root)

    if not metadata:
        metadata = collect_project_metadata(workspace_root)

    table = Table(title="Nexus Workspace Info", border_style="blue", show_header=False)
    table.add_column("Property", style="bold cyan", width=22)
    table.add_column("Value", style="white")

    table.add_row("Root Scope", str(workspace_root))
    table.add_row("Initialized", "Yes" if config.get("initialized") else "No (.nexus not found)")
    table.add_row("Project Name", metadata.get("project_name", workspace_root.name))
    table.add_row("Primary Language", metadata.get("primary_language", "Unknown"))

    langs_str = ", ".join(f"{k} ({v}%)" for k, v in metadata.get("language_percentages", {}).items())
    table.add_row("Languages", langs_str or "None")

    stats = metadata.get("stats", {})
    table.add_row("Files & Dirs", f"{stats.get('total_files', 0)} files, {stats.get('total_directories', 0)} dirs ({stats.get('formatted_size', '')})")

    manifests = ", ".join(metadata.get("manifests", []))
    table.add_row("Manifests", manifests or "None")

    table.add_row("Model", config.get("model", "qwen2.5-coder:7b"))
    table.add_row("Embedding Model", config.get("embedding_model", "mxbai-embed-large:latest"))

    console.print(table)


@app.command("chat")
def chat(
    model: Optional[str] = typer.Option(
        None,
        "--model",
        "-m",
        help="Override the LLM model.",
    ),
    yes: bool = typer.Option(
        False,
        "--yes",
        "-y",
        help="Auto-approve file operations.",
    ),
):
    """Launch an interactive session with the Nexus workspace agent."""
    workspace_root = find_workspace_root()
    if not is_nexus_initialized(workspace_root):
        save_config(workspace_root)
        save_metadata(workspace_root, collect_project_metadata(workspace_root))

    from nexus.agent import NexusAgent

    agent = NexusAgent(workspace_root=workspace_root, model=model, auto_approve=yes)

    console.print(
        Panel(
            f"[bold green]Nexus Interactive Session[/bold green]\n"
            f"Scope: [cyan]{workspace_root}[/cyan] | Model: [cyan]{agent.model_name}[/cyan]\n"
            f"Type [bold yellow]exit[/bold yellow] or [bold yellow]quit[/bold yellow] to leave.",
            border_style="green",
        )
    )

    while True:
        try:
            user_input = Prompt.ask("\n[bold cyan]nexus>[/bold cyan]")
            if not user_input or not user_input.strip():
                continue
            if user_input.strip().lower() in ("exit", "quit", "q"):
                console.print("[dim]Goodbye![/dim]")
                break

            response = agent.run(user_input)
            console.print("\n")
            console.print(Markdown(response))
        except (KeyboardInterrupt, EOFError):
            console.print("\n[dim]Session terminated.[/dim]")
            break


@app.command("tools")
def list_tools():
    """List all registered filesystem and workspace tools."""
    from tools.os_tools import OSFunctions

    os_funcs = OSFunctions()
    table = Table(title="Registered Tools", border_style="cyan")
    table.add_column("Tool Name", style="bold green", width=20)
    table.add_column("Description", style="white")

    for name, func in os_funcs.registry.items():
        doc = (func.__doc__ or "No description").strip()
        table.add_row(name, doc)

    console.print(table)


index_app = typer.Typer(
    name="index",
    help="Codebase Auto-Indexer commands: status, sync, reconcile, and semantic search.",
    add_completion=False,
)
app.add_typer(index_app, name="index")


@index_app.command("status")
def index_status():
    """Display real-time observability status of the auto-indexing subsystem."""
    workspace_root = find_workspace_root()
    from nexus.indexer import get_auto_indexer

    indexer = get_auto_indexer(workspace_root)
    st = indexer.get_status()

    table = Table(title="Codebase Auto-Indexer Status", border_style="cyan", show_header=False)
    table.add_column("Metric", style="bold cyan", width=25)
    table.add_column("Value", style="white")

    table.add_row("Workspace Root", str(workspace_root))
    table.add_row("Service Running", "[green]Yes[/green]" if st.is_running else "[red]No[/red]")
    table.add_row("Filesystem Watcher", "[green]Active (Debouncing)[/green]" if st.is_watcher_active else "[yellow]Inactive[/yellow]")
    table.add_row("Current Activity", st.current_activity)
    table.add_row("Discovered Files", str(st.total_discovered_files))
    table.add_row("Indexed Files", f"[green]{st.total_indexed_files}[/green]")
    table.add_row("Pending Files", f"[yellow]{st.pending_files}[/yellow]")
    table.add_row("Currently Processing", str(st.currently_processing_files))
    table.add_row("Failed Files", f"[red]{st.failed_files}[/red]" if st.failed_files > 0 else "0")
    table.add_row("Total Semantic Chunks", str(st.total_chunks))
    table.add_row("Queue Size", str(st.queue_size))
    table.add_row("Last Successful Sync", st.last_successful_sync or "Never")
    table.add_row("Last Reconciliation", st.last_full_reconciliation or "Never")

    console.print(table)


@index_app.command("sync")
def index_sync(
    timeout: float = typer.Option(
        60.0,
        "--timeout",
        "-t",
        help="Maximum seconds to wait for indexing queue to drain.",
    ),
):
    """Wait for all pending indexing queue tasks to finish processing."""
    workspace_root = find_workspace_root()
    from nexus.indexer import get_auto_indexer

    indexer = get_auto_indexer(workspace_root)
    with console.status(f"[cyan]Synchronizing pending files (queue size: {indexer.queue.size()})...[/cyan]", spinner="dots"):
        finished = indexer.sync(timeout=timeout)

    if finished:
        console.print("[bold green]✔ Codebase index synchronization complete![/bold green]")
    else:
        console.print("[bold yellow]⚠️ Sync timed out before all files finished processing.[/bold yellow]")


@index_app.command("reconcile")
def index_reconcile():
    """Trigger periodic reconciliation between filesystem and indexing manifest."""
    workspace_root = find_workspace_root()
    from nexus.indexer import get_auto_indexer

    indexer = get_auto_indexer(workspace_root)
    with console.status("[cyan]Reconciling filesystem against manifest...[/cyan]", spinner="dots"):
        res = indexer.reconcile()

    table = Table(title="Reconciliation Results", border_style="green", show_header=False)
    table.add_column("Action", style="bold cyan", width=20)
    table.add_column("Count", style="white")

    table.add_row("New Files Enqueued", str(res["added"]))
    table.add_row("Modified Files Enqueued", str(res["modified"]))
    table.add_row("Deleted Files Removed", str(res["deleted"]))

    console.print(table)


@index_app.command("search")
def index_search(
    query: str = typer.Argument(..., help="Natural language query to search across codebase."),
    k: int = typer.Option(5, "--top-k", "-k", help="Number of code chunks to retrieve."),
):
    """Semantically search codebase chunks using vector embeddings."""
    workspace_root = find_workspace_root()
    from nexus.indexer import get_auto_indexer

    indexer = get_auto_indexer(workspace_root)
    with console.status(f"[cyan]Searching codebase for: '{query}'...[/cyan]", spinner="dots"):
        results = indexer.search(query=query, k=k)

    if not results:
        console.print(f"[yellow]No code chunks matched query '{query}'.[/yellow]")
        return

    console.print(f"\n[bold green]Top {len(results)} Semantic Matches for: '{query}'[/bold green]\n")
    for i, doc in enumerate(results, 1):
        rel_file = doc.metadata.get("file_path", "unknown")
        lang = doc.metadata.get("language", "text")
        idx = doc.metadata.get("chunk_index", 0)
        panel_title = f"Match {i}: {rel_file} (Chunk #{idx}, Lang: {lang})"
        console.print(Panel(doc.page_content, title=panel_title, border_style="blue"))


if __name__ == "__main__":
    app()
