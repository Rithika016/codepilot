"""Language detection, Python AST parsing, and Tree-sitter abstraction."""

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

EXT_LANGUAGE_MAP: dict[str, str] = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".sql": "sql",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".json": "json",
    ".toml": "toml",
    ".md": "markdown",
    ".sh": "shell",
}

BUILD_SYSTEM_FILES: dict[str, str] = {
    "pyproject.toml": "python-pep621",
    "requirements.txt": "pip",
    "setup.py": "setuptools",
    "package.json": "npm",
    "pnpm-lock.yaml": "pnpm",
    "Cargo.toml": "cargo",
    "go.mod": "go-mod",
    "Dockerfile": "docker",
    "Makefile": "make",
}


@dataclass
class ParsedFileInfo:
    """Structured symbols, imports, and interfaces extracted from a source file."""

    language: str
    line_count: int
    is_test: bool
    symbols: list[dict[str, Any]] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    interfaces: list[str] = field(default_factory=list)
    summary_text: str = ""


class CodeParser(Protocol):
    """Protocol for language-specific AST / Tree-sitter parsers."""

    def parse(self, rel_path: str, content: str) -> ParsedFileInfo:
        ...


def detect_language(rel_path: str) -> str:
    """Detect programming language from file extension."""
    return EXT_LANGUAGE_MAP.get(Path(rel_path).suffix.lower(), "text")


def is_test_file(rel_path: str) -> bool:
    """Heuristic check for test files."""
    lower = rel_path.lower()
    name = Path(lower).name
    return (
        "/tests/" in f"/{lower}"
        or "/test/" in f"/{lower}"
        or name.startswith("test_")
        or name.endswith("_test.py")
        or ".test." in name
        or ".spec." in name
    )


def detect_build_systems(file_paths: list[str]) -> list[str]:
    """Detect build systems from repository root/manifest files."""
    found: set[str] = set()
    for p in file_paths:
        name = Path(p).name
        if name in BUILD_SYSTEM_FILES:
            found.add(BUILD_SYSTEM_FILES[name])
    return sorted(found)


class PythonAstParser:
    """Extracts symbols, imports, and interfaces using Python's built-in AST."""

    def parse(self, rel_path: str, content: str) -> ParsedFileInfo:
        lines = content.splitlines()
        symbols: list[dict[str, Any]] = []
        imports: list[str] = []
        interfaces: list[str] = []

        try:
            tree = ast.parse(content, filename=rel_path)
        except SyntaxError:
            return ParsedFileInfo(
                language="python",
                line_count=len(lines),
                is_test=is_test_file(rel_path),
                summary_text=f"Python file {rel_path} (syntax error during AST parse)",
            )

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports.append(alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imports.append(node.module)
            elif isinstance(node, ast.ClassDef):
                symbols.append({
                    "name": node.name,
                    "kind": "class",
                    "start_line": node.lineno,
                    "end_line": getattr(node, "end_lineno", node.lineno),
                })
                if not node.name.startswith("_"):
                    interfaces.append(f"class {node.name}")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                symbols.append({
                    "name": node.name,
                    "kind": "async_function" if isinstance(node, ast.AsyncFunctionDef) else "function",
                    "start_line": node.lineno,
                    "end_line": getattr(node, "end_lineno", node.lineno),
                })
                if not node.name.startswith("_"):
                    args = [a.arg for a in node.args.args]
                    interfaces.append(f"def {node.name}({', '.join(args)})")

        unique_imports = sorted(set(imports))
        summary = f"{rel_path}: {len(symbols)} symbols, imports {', '.join(unique_imports[:8])}"
        return ParsedFileInfo(
            language="python",
            line_count=len(lines),
            is_test=is_test_file(rel_path),
            symbols=symbols,
            imports=unique_imports,
            interfaces=interfaces[:30],
            summary_text=summary,
        )


_TS_FUNC_RE = re.compile(r"^(?:export\s+)?(?:async\s+)?function\s+([A-Za-z0-9_]+)\s*\(")
_TS_CLASS_RE = re.compile(r"^(?:export\s+)?(?:class|interface|type)\s+([A-Za-z0-9_]+)")
_TS_IMPORT_RE = re.compile(r"""import\s+.*?\s+from\s+['"]([^'"]+)['"]""")


class TreeSitterFallbackParser:
    """Tree-sitter abstraction with regex/structural fallback for JS/TS and other languages."""

    def parse(self, rel_path: str, content: str) -> ParsedFileInfo:
        lang = detect_language(rel_path)
        lines = content.splitlines()
        symbols: list[dict[str, Any]] = []
        imports: list[str] = []
        interfaces: list[str] = []

        for idx, line in enumerate(lines, start=1):
            stripped = line.strip()
            if m := _TS_IMPORT_RE.search(stripped):
                imports.append(m.group(1))
            if m := _TS_FUNC_RE.match(stripped):
                name = m.group(1)
                symbols.append({"name": name, "kind": "function", "start_line": idx, "end_line": idx})
                if stripped.startswith("export"):
                    interfaces.append(f"export function {name}")
            elif m := _TS_CLASS_RE.match(stripped):
                name = m.group(1)
                symbols.append({"name": name, "kind": "type", "start_line": idx, "end_line": idx})
                if stripped.startswith("export"):
                    interfaces.append(f"export {name}")

        return ParsedFileInfo(
            language=lang,
            line_count=len(lines),
            is_test=is_test_file(rel_path),
            symbols=symbols,
            imports=sorted(set(imports)),
            interfaces=interfaces[:30],
            summary_text=f"{rel_path} ({lang}): {len(symbols)} symbols",
        )


_PY_PARSER = PythonAstParser()
_TS_PARSER = TreeSitterFallbackParser()


def parse_source_file(rel_path: str, content: str) -> ParsedFileInfo:
    """Dispatch file parsing to Python AST or Tree-sitter/fallback parser."""
    if detect_language(rel_path) == "python":
        return _PY_PARSER.parse(rel_path, content)
    return _TS_PARSER.parse(rel_path, content)
