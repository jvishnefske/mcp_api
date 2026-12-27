"""Import the repository root as the ``mcp_api`` package, whatever the checkout is called."""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

if "mcp_api" not in sys.modules:
    spec = importlib.util.spec_from_file_location(
        "mcp_api", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
    )
    package = importlib.util.module_from_spec(spec)
    sys.modules["mcp_api"] = package
    spec.loader.exec_module(package)
