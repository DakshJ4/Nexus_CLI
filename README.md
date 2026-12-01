# Nexus CLI ⚡

An autonomous, local AI developer agent and CLI assistant powered by Ollama and LangChain.

Nexus registers your project workspace root as its active scope, collects metadata, answers complex queries, inspects code, explains architectures, and performs file operations safely bounded within your workspace.

---

## 🚀 Quick Start

### 1. Requirements & Setup
- Python 3.12+
- [Ollama](https://ollama.ai) installed and running locally with:
  ```bash
  ollama pull qwen2.5-coder:7b
  ollama pull mxbai-embed-large:latest
  ```

### 2. Installation
Install the project dependencies and register the `nexus` command:
```bash
uv pip install -e .
```

---

## 🛠 Available Commands

### `nexus init [PATH]`
Registers the specified directory (defaults to current directory `.`) as the project scope:
- Creates `.nexus/config.json` tracking the workspace root and model settings.
- Scans the project to gather language breakdowns, file counts, and configuration manifests (`.nexus/metadata.json`).
- Automatically indexes available tool specifications into the vector database.

```bash
nexus init .
```

### `nexus query "<PROMPT>"`
Launches the autonomous agent with full tool capabilities (read files, write files, inspect directories, grep code):
```bash
# Ask questions about project logic
nexus query "How does the ingestion process in rag/ work?"

# Have Nexus create or edit files (-y auto-approves file writes)
nexus query "Create a script test_demo.py that verifies OSFunctions" -y

# Verbose mode to see reasoning and tool calls
nexus query "Find where BaseTool is defined" -v
```

### `nexus explain <PATH>`
Provides an in-depth architectural or code explanation of a specific directory or file:
```bash
# Explain a directory and its modules
nexus explain rag
nexus explain models

# Explain a specific file
nexus explain models/base.py
nexus explain tools/os_tools.py
```

### `nexus info`
Displays current workspace scope, initialization status, detected primary languages, and active models:
```bash
nexus info
```

### `nexus tools`
Lists all safe, workspace-bounded filesystem and OS tools available to the agent:
```bash
nexus tools
```

### `nexus chat`
Starts an interactive terminal session with the agent:
```bash
nexus chat
```

---

## 🔒 Security & Scope Boundaries
All filesystem tools (`read_file`, `write_file`, `list_directory`, `delete_file`, etc.) enforce path resolution strictly within the registered workspace scope, rejecting any directory traversal (`..`) or symlink escape outside the allowed root.
