"""Add any useful functions or tools."""

from pathlib import Path

# Searches upwards from the current file's directory for a marker file/folder
def get_global_project_root() -> Path:
    for p in Path(__file__).resolve().parents:
        if (p / '.git').exists():
            return p
    return Path(__file__).resolve().parent
