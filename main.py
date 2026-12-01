import sys
from pathlib import Path

# Ensure root directory is on python path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from nexus.cli import app

if __name__ == "__main__":
    app()
