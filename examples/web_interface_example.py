# Example usage of the PyOrchestrate Web Interface

"""
This example shows how to start the web interface server
that provides HTTP access to orchestrator data.
"""

import os
import sys

# Add the parent directory to the path to import PyOrchestrate
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

from PyOrchestrate.web_interface.server import WebServerConfig, PyOrchestrateWebServer


def main():
    """Example of running the web interface."""

    # Configuration
    config = WebServerConfig(
        host="127.0.0.1",
        port=8000,
        socket_path="tcp://127.0.0.1:5555",
        enable_auth=False,  # Set to True in production
        cors_origins=["http://localhost:3000"],
    )

    # Create and run server
    server = PyOrchestrateWebServer(config)

    base = f"http://{config.host}:{config.port}"
    print("Starting PyOrchestrate Web Interface")
    print(f"Web console: {base}/")
    print(f"API reference: {base}/docs")
    print(f"Orchestrator address: {config.socket_path}")
    print()
    print("Read endpoints, all answering JSON:")
    for path in (
        "/api/health",
        "/api/console",
        "/api/orchestrator/status",
        "/api/orchestrator/stats",
        "/api/agents",
        "/api/agents/{agent_name}",
        "/api/workloads",
        "/api/workloads/{name}",
        "/api/history",
        "/api/history/stats",
        "/api/manifest",
    ):
        print(f"  GET {path}")

    try:
        server.run()
    except KeyboardInterrupt:
        print("\nShutting down...")


if __name__ == "__main__":
    main()
