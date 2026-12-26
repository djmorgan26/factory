"""Architecture rules: the core never imports a vendor SDK; only listed adapters may.

Adapters import their SDK lazily (inside a function), so importing the factory
never needs it installed. Add an adapter to ADAPTERS only in the PR that adds it.
"""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"

VENDOR_SDKS = (
    "anthropic",
    "openai",
    "google.auth",
    "google.cloud",
    "google.genai",
    "google.generativeai",
    "vertexai",
    "azure",
    "boto3",
    "botocore",
    "mistralai",
    "cohere",
    "litellm",
    "claude_agent_sdk",
    "claude_code_sdk",
    "langchain_anthropic",
    "langchain_openai",
    "langchain",
    "langchain_core",
    "langgraph",
    "deepagents",
)

# Files (relative to src/) allowed to import a vendor SDK, and only inside functions.
ADAPTERS = {
    "factory/secrets/gcp.py",
    "factory/workers/deep_agents.py",
}


def is_vendor(module: str) -> bool:
    return any(module == sdk or module.startswith(sdk + ".") for sdk in VENDOR_SDKS)


def vendor_imports(source: str) -> list[tuple[int, str, bool]]:
    """Every vendor import as (line, module, at_module_level)."""
    tree = ast.parse(source)
    in_function: set[ast.AST] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            in_function.update(ast.walk(node))
            in_function.discard(node)

    found = []
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names = [node.module, *(f"{node.module}.{a.name}" for a in node.names)]
        elif (
            isinstance(node, ast.Call)
            and getattr(node.func, "attr", getattr(node.func, "id", None))
            in ("import_module", "__import__")
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            names = [node.args[0].value]
        for name in names:
            if is_vendor(name):
                found.append((node.lineno, name, node not in in_function))
                break
    return found


def test_only_adapters_import_vendor_sdks_and_only_lazily():
    problems = []
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        for line, module, top_level in vendor_imports(path.read_text(encoding="utf-8")):
            if rel not in ADAPTERS:
                problems.append(f"{rel}:{line} imports {module}; only adapters may")
            elif top_level:
                problems.append(f"{rel}:{line} imports {module} at module level; import lazily")
    assert not problems, "\n".join(problems)


def test_the_checker_finds_vendor_imports():
    source = """
import json
import anthropic
from google.cloud import secretmanager
from google import genai
import importlib

def lazy():
    import openai
    return importlib.import_module("azure.identity")
"""
    found = vendor_imports(source)
    assert [(m, top) for _, m, top in found] == [
        ("anthropic", True),
        ("google.cloud", True),
        ("google.genai", True),
        ("openai", False),
        ("azure.identity", False),
    ]
    assert not vendor_imports("import googleapiclient_like\nfrom openaix import y\n")
