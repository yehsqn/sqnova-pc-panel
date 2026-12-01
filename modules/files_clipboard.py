"""Safe file browsing, upload/download, and Windows clipboard sync."""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Any

import pyperclip


def resolve_safe_path(roots: dict[str, Path], root_key: str, rel_path: str = "") -> Path:
    """Resolve a path strictly inside one of the configured root directories."""
    if root_key not in roots:
        raise ValueError(f"Geçersiz kök dizin: {root_key}")

    root_dir = roots[root_key].resolve()
    cleaned = rel_path.strip().lstrip("/\\")
    target = (root_dir / cleaned).resolve() if cleaned else root_dir

    if not target.is_relative_to(root_dir):
        raise PermissionError("Kök dizin dışına erişim engellendi.")
    return target


def list_directory(roots: dict[str, Path], root_key: str, rel_path: str = "") -> dict[str, Any]:
    """List folders and files inside a safe directory."""
    target = resolve_safe_path(roots, root_key, rel_path)
    if not target.exists() or not target.is_dir():
        raise FileNotFoundError("Klasör bulunamadı.")

    root_dir = roots[root_key].resolve()
    current_rel = "" if target == root_dir else target.relative_to(root_dir).as_posix()

    entries: list[dict[str, Any]] = []
    for item in target.iterdir():
        try:
            stat = item.stat()
            is_dir = item.is_dir()
            entries.append(
                {
                    "name": item.name,
                    "rel_path": item.relative_to(root_dir).as_posix(),
                    "is_dir": is_dir,
                    "size": 0 if is_dir else stat.st_size,
                    "modified": int(stat.st_mtime),
                }
            )
        except (PermissionError, OSError):
            continue

    entries.sort(key=lambda e: (not e["is_dir"], e["name"].lower()))
    return {
        "root": root_key,
        "current_path": current_rel,
        "full_path": str(target),
        "entries": entries[:300],
    }


def sanitize_filename(filename: str) -> str:
    """Strip directory parts and unsafe characters from an uploaded filename."""
    name = Path(filename).name.strip()
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    return name or "dosya"


def create_folder(roots: dict[str, Path], root_key: str, rel_path: str, folder_name: str) -> dict[str, str]:
    """Create a subfolder inside a safe root directory."""
    parent = resolve_safe_path(roots, root_key, rel_path)
    if not parent.exists() or not parent.is_dir():
        raise FileNotFoundError("Üst klasör bulunamadı.")
    clean_name = sanitize_filename(folder_name)
    if clean_name in (".", ".."):
        raise ValueError("Geçersiz klasör adı.")
    new_dir = (parent / clean_name).resolve()
    root_dir = roots[root_key].resolve()
    if not new_dir.is_relative_to(root_dir):
        raise PermissionError("Kök dizin dışına erişim engellendi.")
    new_dir.mkdir(parents=True, exist_ok=True)
    return {"name": new_dir.name, "rel_path": new_dir.relative_to(root_dir).as_posix()}


def delete_entry(roots: dict[str, Path], root_key: str, rel_path: str) -> dict[str, str]:
    """Delete a file or folder strictly inside a safe root (never the root itself)."""
    target = resolve_safe_path(roots, root_key, rel_path)
    root_dir = roots[root_key].resolve()
    if target == root_dir:
        raise PermissionError("Kök dizin silinemez.")
    if not target.exists():
        raise FileNotFoundError("Dosya veya klasör bulunamadı.")
    if target.is_dir():
        shutil.rmtree(target)
    else:
        target.unlink()
    return {"deleted": target.name}


def open_entry_on_pc(roots: dict[str, Path], root_key: str, rel_path: str) -> dict[str, str]:
    """Open a file or folder directly on the PC desktop via Windows shell."""
    target = resolve_safe_path(roots, root_key, rel_path)
    if not target.exists():
        raise FileNotFoundError("Dosya veya klasör bulunamadı.")
    os.startfile(str(target))
    return {"opened": target.name}


def get_clipboard_text() -> str:
    """Read text from the Windows clipboard."""
    try:
        return pyperclip.paste() or ""
    except Exception:
        return ""


def set_clipboard_text(text: str) -> str:
    """Write text to the Windows clipboard."""
    pyperclip.copy(text)
    return text
