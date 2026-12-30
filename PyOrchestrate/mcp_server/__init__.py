"""
MCP server for PyOrchestrate.

``pyorchestrate-mcp`` exposes a running orchestrator to MCP clients (Claude
Desktop, Claude Code and other applications that speak the Model Context
Protocol) as a set of tools. It is a thin adapter: every tool call becomes a
command sent to the orchestrator's command interface, the same one the CLI and
the web interface use, and the orchestrator's ``allowed_commands`` decide what
is permitted.

Requires the ``mcp`` extra:
``pip install "PyOrchestrate[mcp] @ git+https://github.com/giulio333/PyOrchestrate.git"``.
"""

from PyOrchestrate.mcp_server.server import create_server

__all__ = ["create_server", "main"]


def main() -> None:
    """Run ``pyorchestrate-mcp``; see :mod:`PyOrchestrate.mcp_server.__main__`."""
    from PyOrchestrate.mcp_server.__main__ import main as _main

    _main()
