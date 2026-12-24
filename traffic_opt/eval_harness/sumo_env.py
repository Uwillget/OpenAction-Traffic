# -*- coding: utf-8 -*-
"""Cross-platform SUMO binary & SUMO_HOME discovery utilities (Windows & Linux)."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Iterable


def resolve_sumo_home(explicit: str | None = None) -> Path:
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    if os.environ.get("SUMO_HOME"):
        candidates.append(Path(os.environ["SUMO_HOME"]))
    try:
        import sumo as _sumo_pkg  # official eclipse-sumo PyPI wheel
        if getattr(_sumo_pkg, "SUMO_HOME", None):
            candidates.append(Path(_sumo_pkg.SUMO_HOME))
    except Exception:
        pass
    candidates.extend([
        Path("/opt/sumo"),
        Path("/usr/share/sumo"),
        Path("/usr/local/share/sumo"),
        Path(r"C:\Program Files\SUMO"),
    ])
    exe_name = "sumo.exe" if os.name == "nt" else "sumo"
    for candidate in candidates:
        if (candidate / "bin" / exe_name).exists():
            return candidate.resolve()
        if (candidate / "tools" / "sumolib").exists() and shutil.which("sumo"):
            return candidate.resolve()
    raise RuntimeError("SUMO_HOME was not found. Set the SUMO_HOME environment variable or install eclipse-sumo.")


def sumo_binary(name: str, sumo_home: Path) -> Path:
    executable = sumo_home / "bin" / f"{name}{'.exe' if os.name == 'nt' else ''}"
    if executable.exists():
        return executable
    found = shutil.which(name)
    if found:
        return Path(found).resolve()
    raise RuntimeError(f"SUMO binary not found: {name}")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def run_checked(
    command: Iterable[str],
    cwd: Path | None = None,
    log_path: Path | None = None,
) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    result = subprocess.run(
        list(map(str, command)),
        cwd=str(cwd) if cwd else None,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    if log_path:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(result.stdout, encoding="utf-8")
    if result.returncode != 0:
        tail = "\n".join(result.stdout.splitlines()[-30:])
        raise RuntimeError(f"Command failed ({result.returncode}): {' '.join(map(str, command))}\n{tail}")
    return result
