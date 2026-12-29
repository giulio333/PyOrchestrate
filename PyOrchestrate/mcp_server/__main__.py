"""
Entry point of ``pyorchestrate-mcp``.

An MCP client starts this program as a child process and speaks to it on
standard input and output, so nothing but the protocol may be written to
stdout. Run it with ``pyorchestrate-mcp`` or ``python -m PyOrchestrate.mcp_server``.
"""

import argparse
from typing import List, Optional

from PyOrchestrate.cli import CLIConstants
from PyOrchestrate.mcp_server.server import create_server


def _positive_float(value: str) -> float:
    """Parse a timeout: a negative one would make every tool call hang."""
    number = float(value)
    if number <= 0:
        raise argparse.ArgumentTypeError(f"must be positive, got {value}")
    return number


def build_parser() -> argparse.ArgumentParser:
    """Return the command-line parser of ``pyorchestrate-mcp``."""
    parser = argparse.ArgumentParser(
        prog="pyorchestrate-mcp",
        description="Expose a running PyOrchestrate orchestrator to MCP clients.",
    )
    parser.add_argument(
        "--address",
        default=CLIConstants.DEFAULT_ZMQ_ADDRESS,
        help="ZeroMQ address of the orchestrator command interface",
    )
    parser.add_argument(
        "--allow-control",
        action="store_true",
        help=(
            "Also expose the tools that scale Deployments, cancel Jobs and run "
            "them, and the capabilities declared with side effects"
        ),
    )
    parser.add_argument(
        "--service",
        action="append",
        metavar="NAME",
        help=(
            "Show only the capabilities of this Service; repeat it for more. It "
            "limits what the model sees, not what can be called (default: all)"
        ),
    )
    parser.add_argument(
        "--timeout",
        type=_positive_float,
        default=5.0,
        help="Seconds each tool call waits for the orchestrator",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> None:
    """Parse the arguments and serve the MCP protocol on stdio."""
    args = build_parser().parse_args(argv)
    server = create_server(
        args.address,
        allow_control=args.allow_control,
        timeout=args.timeout,
        services=args.service,
    )
    server.run("stdio")


if __name__ == "__main__":
    main()
