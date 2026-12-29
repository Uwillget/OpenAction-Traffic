# -*- coding: utf-8 -*-
"""AST-verified restricted Python module loader for untrusted online TraCI controllers."""
from __future__ import annotations

import ast
import builtins as _builtins
import traceback
from dataclasses import dataclass
from typing import Any, Callable


class CodeSecurityError(Exception):
    pass


_DEFAULT_FORBIDDEN_CALLS = {
    "open", "exec", "eval", "compile", "input", "getattr", "setattr", "delattr",
    "vars", "globals", "locals", "dir", "type", "object", "memoryview",
    "breakpoint", "help", "super",
}

_SAFE_BUILTIN_NAMES = {
    "abs", "all", "any", "bool", "chr", "dict", "enumerate", "Exception", "float",
    "int", "isinstance", "len", "list", "max", "min", "object", "ord", "range", "reversed",
    "round", "set", "sorted", "str", "sum", "tuple", "zip", "print",
    "ValueError", "RuntimeError", "TypeError", "KeyError", "IndexError",
    "ZeroDivisionError", "ArithmeticError", "AssertionError", "StopIteration",
}


@dataclass
class LoadedCode:
    namespace: dict[str, Any]
    filename: str
    code: str


def _top_level(name: str) -> str:
    return name.split(".", 1)[0]


def _validate_ast(tree: ast.AST, allowed_import_roots: set[str]) -> None:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _top_level(alias.name) not in allowed_import_roots:
                    if _top_level(alias.name) == "traci":
                        raise CodeSecurityError(
                            "Import not allowed: traci (do NOT write 'import traci' in controller.py; "
                            "call methods directly on the injected `traci` object passed to Controller.__init__(self, traci))."
                        )
                    raise CodeSecurityError(f"Import not allowed: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                raise CodeSecurityError("Relative imports are not allowed.")
            mod = node.module or ""
            if _top_level(mod) not in allowed_import_roots:
                if _top_level(mod) == "traci":
                    raise CodeSecurityError(
                        "Import not allowed: traci (do NOT import traci in controller.py; "
                        "use the injected `traci` argument in Controller.__init__(self, traci) directly)."
                    )
                raise CodeSecurityError(f"Import not allowed: {mod}")
            for alias in node.names:
                if alias.name == "*":
                    raise CodeSecurityError("Wildcard imports are not allowed.")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__"):
                raise CodeSecurityError("Dunder attribute access is not allowed.")
        elif isinstance(node, ast.Name):
            if node.id.startswith("__"):
                raise CodeSecurityError(f"Name not allowed: {node.id}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _DEFAULT_FORBIDDEN_CALLS:
                raise CodeSecurityError(f"Call not allowed: {node.func.id}")


def load_restricted_module(
    code: str,
    allowed_import_roots: set[str],
    extra_globals: dict[str, Any] | None = None,
    filename: str = "<submission>.py",
) -> LoadedCode:
    """Validate + exec a submission module with restricted builtins.

    Dunder attribute access is blocked.  Import roots are whitelisted; all file,
    process, network and TraCI access must go through objects explicitly placed
    in the module namespace by the harness.
    """
    tree = ast.parse(code, filename=filename)
    _validate_ast(tree, allowed_import_roots)

    def safe_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level:
            raise ImportError("Relative imports are not allowed")
        if _top_level(name) not in allowed_import_roots:
            raise ImportError(f"Import not allowed: {name}")
        return _builtins.__import__(name, globals, locals, fromlist, level)

    def _noop_print(*args, **kwargs):
        return None

    safe_builtins: dict[str, Any] = {
        "__build_class__": _builtins.__build_class__,
        "__import__": safe_import,
        "print": _noop_print,
    }
    for name in _SAFE_BUILTIN_NAMES:
        if name in _builtins.__dict__:
            safe_builtins[name] = _builtins.__dict__[name]

    # Use ONE namespace as both globals and locals: imported names and classes
    # must be visible from function/class bodies (whose __globals__ is this dict).
    namespace: dict[str, Any] = {
        "__name__": "submission",
        "__file__": filename,
        "__builtins__": safe_builtins,
    }
    if extra_globals:
        namespace.update(extra_globals)
    exec(compile(tree, filename, "exec"), namespace)
    return LoadedCode(namespace=namespace, filename=filename, code=code)


def safe_exception_message(exc: BaseException) -> str:
    # Do not expose host paths to the model.  Exceptions raised inside
    # controller/build code include the source location of the submission file,
    # which is enough for debugging.
    frames = traceback.extract_tb(exc.__traceback__)
    last = frames[-1] if frames else None
    filename = ""
    if last is not None:
        filename = last.filename.replace("\\", "/").rsplit("/", 1)[-1]
    # Only reveal source locations for the submitted files themselves. Harness
    # validation errors must not leak absolute host paths into model feedback.
    loc = f"{filename}:{last.lineno}" if last and filename in {"strategy.py", "build.py", "controller.py"} else ""
    msg = f"{type(exc).__name__}: {exc}"
    return f"{msg} [{loc}]" if loc else msg
