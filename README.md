# PyOrchestrate Framework

[![PyOrchestrate Test](https://github.com/giulio333/PyOrchestrate/actions/workflows/python-app.yml/badge.svg)](https://github.com/giulio333/PyOrchestrate/actions/workflows/python-app.yml)

**PyOrchestrate** is a Python framework designed to simplify the creation and management of multi-process and
multi-thread architectures. It provides a structured approach to orchestrating tasks, allowing developers to focus on
logic while the framework handles complexities like process and thread management.

📚 **[Read the documentation →](https://pyorchestrate.mintlify.app)**

This README is a tour of the framework. The documentation site covers every
class, option and command in depth, and the
[API Reference](https://pyorchestrate.mintlify.app/api/agent) is generated from
the project's docstrings.

### Preview the documentation locally

From the repository root, with Node.js 20.17 or newer, run:

```bash
cd docs
npx mint dev
```

Open [localhost:3000](http://localhost:3000). See [Contributing](https://github.com/giulio333/PyOrchestrate/blob/main/CONTRIBUTING.md#documentation) for link checks and API reference generation.

## Features

- **Centralized Management**: the **Orchestrator** provides unified control over all agents
- **Flexible Execution Models**: every agent comes in a process and a thread flavour
- **Multiple Agent Types**: base, consumer, looping, periodic, async, pool and program agents for different execution patterns
- **Configuration-First Design**: inner `Config` classes with type hints and validation
- **Plugin System**: inner `Plugin` classes extend an agent without subclassing it
- **Inter-Agent Communication**: ZeroMQ plugins (Pair, PubSub, PushPull, ReqRep, RouterDealer) plus a Poller for watching several sockets at once
- **Lifecycle Management**: automated setup, execution and cleanup of agent resources
- **Structured Logging**: Loguru-based logging with per-agent log files
- **CLI and Web Interface**: inspect and drive a running orchestrator from outside

* * *

## Installation

Python 3.11+ is required.

The package is `pyorchestrate-framework`, and you import it as `PyOrchestrate`. It is in alpha:
until the first stable version, this installs the latest pre-release.

``` bash
uv add pyorchestrate-framework
```

With pip:

``` bash
pip install pyorchestrate-framework
```

This also installs the `pyorchestrate` CLI. Install the `web` extra for the
monitoring interface and the embedded HTTP gateway:

``` bash
uv add "pyorchestrate-framework[web]"
```

To try what is not released yet, install from the repository:

``` bash
uv add "pyorchestrate-framework @ git+https://github.com/giulio333/PyOrchestrate.git"
```

With Docker there is nothing to install: put `FROM ghcr.io/giulio333/pyorchestrate` and
`COPY . .` in the `Dockerfile` of your project. See
[Docker](https://pyorchestrate.mintlify.app/learn/introduction/docker).

For development, [`uv`](https://docs.astral.sh/uv/) reproduces the exact locked
environment, dev tools included — see [CONTRIBUTING.md](https://github.com/giulio333/PyOrchestrate/blob/main/CONTRIBUTING.md):

``` bash
uv sync --extra web
uv run pytest -n auto
```

* * *

## Quick Start

Define an agent by inheriting from one of the built-in classes, then hand it to
an `Orchestrator`. Here is a `FileWriter` that logs a message every second and
stops after five cycles ([`examples/single_file/agents/example_periodic_agent.py`](https://github.com/giulio333/PyOrchestrate/blob/main/examples/single_file/agents/example_periodic_agent.py)):

``` python
from PyOrchestrate import JobSpec, Orchestrator
from PyOrchestrate.agent import PeriodicProcessAgent


class FileWriter(PeriodicProcessAgent):
    """Agent Class that logs a message periodically."""

    class Config(PeriodicProcessAgent.Config):
        """Process agent configuration class."""

        limit = 5
        execution_interval = 1
        directory: str = "/tmp"

    config: Config

    def setup(self):
        self.logger.info(f"FileWriter {self.name} initialized. pid={self.pid}")
        self.logger.info(f"Working with directory: {self.config.directory}")

    def runner(self):
        self.logger.info("Doing some work")


if __name__ == "__main__":
    with Orchestrator() as orchestrator:
        orchestrator.apply(JobSpec("FileWriter", FileWriter))
        # the same agent, with another configuration
        custom = FileWriter.Config(execution_interval=0.2, directory="/tmp2")
        orchestrator.apply(JobSpec("FileWriter2", FileWriter, config=custom))
```

Agents log to `logs/<AgentName>.log` in the working directory, one file per agent. To
choose another directory, call `LoggerFactory.set_defaults(log_path=...)` before you
create the orchestrator; to write no log file at all, pass `to_file=False`. See
[Logging](https://pyorchestrate.mintlify.app/learn/config_and_validation#logging).

One convention is worth learning early: **re-declare the annotation**
(`config: Config`, `plugin: Plugin`) below the inner class. The framework finds the
inner class without it, but the annotation is what gives type checkers and editors
your own settings on `self.config` instead of the base class's.

The hooks, such as `setup` and `runner`, do not have to call `super()`. Code that
calls it works too.

→ [Getting started](https://pyorchestrate.mintlify.app/learn/agents/index) ·
[Configuration and validation](https://pyorchestrate.mintlify.app/learn/config_and_validation)

* * *

## Agent Types

Each type exists in a `Process` and a `Thread` flavour: pick a process for
CPU-bound, isolated work, a thread for I/O-bound work that shares memory.

| Type | Hook to implement | Use it for |
| --- | --- | --- |
| [`BaseAgent`](https://pyorchestrate.mintlify.app/learn/agents/built-in-agents/baseagent) | `execute` | a task that runs once |
| [`ConsumerAgent`](https://pyorchestrate.mintlify.app/learn/agents/built-in-agents/consumeragent) | `receive`, `handle` | messages from a queue, a socket or a folder, one at a time |
| [`LoopingAgent`](https://pyorchestrate.mintlify.app/learn/agents/built-in-agents/loopingagent) | `cycle` | continuous processing, as fast as it can go |
| [`PeriodicAgent`](https://pyorchestrate.mintlify.app/learn/agents/built-in-agents/periodicagent) | `runner` | work on a schedule, with delay compensation |
| [`AsyncAgent`](https://pyorchestrate.mintlify.app/learn/agents/built-in-agents/asyncagent) | `async def routine` | many connections at once, with libraries that use `async` |
| [`PoolAgent`](https://pyorchestrate.mintlify.app/learn/agents/built-in-agents/poolagent) | `setup` | a *group* of collaborating agents supervised by an inner orchestrator |
| [`ProgramAgent`](https://pyorchestrate.mintlify.app/learn/agents/built-in-agents/programagent) | `command` | a program that is not written in Python |

Every type drives your hook from a `@final` method you must not override —
`ConsumerAgent.execute`, `LoopingAgent.execute`, `PeriodicAgent.cycle`,
`AsyncAgent.execute`, `PoolAgent.runner`, `ProgramAgent.execute` — so implement
the one named in the table. A `PoolAgent` applies its child workloads in `setup`
and can observe each supervision pass through `pre_runner` and `post_runner`.

* * *

## Plugins

Plugins extend an agent through the inner `Plugin` class. The communication
plugins wrap the ZeroMQ patterns — `ZeroMQPair`, `ZeroMQPubSub`,
`ZeroMQPushPull`, `ZeroMQReqRep`, `ZeroMQRouterDealer` — with `ZeroMQPoller`
for serving several sockets at once.

``` python
from PyOrchestrate.agent import ConsumerProcessAgent, PeriodicProcessAgent
from PyOrchestrate.plugins import SocketType, ZeroMQPubSub


class Publisher(PeriodicProcessAgent):

    class Config(PeriodicProcessAgent.Config):
        limit = 100
        execution_interval = 0.05
        counter: int = 1

    class Plugin(PeriodicProcessAgent.Plugin):
        zmq = ZeroMQPubSub("tcp://*:5556", SocketType.PUB)

    config: Config
    plugin: Plugin

    def runner(self):
        self.plugin.zmq.send(f"Message {self.config.counter}".encode())
        self.config.counter += 1

    def on_close(self):
        self.plugin.zmq.send(b"END")


class Subscriber(ConsumerProcessAgent[bytes]):

    class Plugin(ConsumerProcessAgent.Plugin):
        zmq = ZeroMQPubSub("tcp://localhost:5556", SocketType.SUB)

    plugin: Plugin

    def receive(self, timeout):
        return self.plugin.zmq.recv(timeout=timeout)

    def handle(self, message):
        self.logger.info(f"Received: {message.decode()}")

        if message == b"END":
            self.stop()
```

Plugins are initialized after the configuration is validated and before
`setup()`, and are reachable as `self.plugin.<name>`.

> [!WARNING]
> Do not bind an agent socket to port **5555**. That is the orchestrator's own
> default `command_zmq_address`: an agent binding it collides with the
> `CommandInterface` and silently never delivers a message. Use another port,
> as the examples do.

→ [Communication plugins](https://pyorchestrate.mintlify.app/learn/agents/plugins/communication-plugins) ·
runnable examples in [`examples/single_file/communication/`](https://github.com/giulio333/PyOrchestrate/tree/main/examples/single_file/communication/)

* * *

## Command Line Interface

`pyorchestrate create` asks a few questions and makes a project that runs at once:
an agent, a manifest or a Python starter, a plugin and a test to start from. See
[Project structure](https://pyorchestrate.mintlify.app/learn/introduction/project-structure).
Runtime commands use ZeroMQ.

| Command | Description |
| --- | --- |
| `ps` | list all agents and their status |
| `status` | orchestrator or single-agent status |
| `workloads` | list Deployments and Jobs |
| `workload-status NAME` | inspect one workload |
| `scale NAME REPLICAS` / `cancel NAME` | set a Deployment target or cancel a Job |
| `run-job NAME` | run a Job, for the first time or again |
| `history` / `history-stats` | event history and aggregated statistics |
| `stats` | live resource usage, like `docker stats` |
| `commands` | list the commands this orchestrator allows |
| `capabilities` / `invoke` | list the capabilities of the Services and call one |
| `agents [CLASS]` | show how the agent classes in use are made, and what to correct in them |
| `shutdown` | shut the orchestrator down gracefully |

`pyorchestrate-web` serves a web console (a timeline of the runs, the
workloads with their replicas, how each agent class is made and what to correct in it,
the event history, what the agents write and, if you allow it, scale, cancel and run) and the same information as a JSON API (requires the `web`
extra). To try it: `uv run --extra web --extra manifest python examples/single_file/interfaces/web_interface_example.py`.

Beside an orchestrator that is already running, start only the console and open
<http://127.0.0.1:8000>:

```bash
pyorchestrate-web --allow-control
```

To change something from it, the orchestrator has to name the console too:
`allowed_commands={"cli": "development", "console": "development"}`. See
[Command Permissions](https://pyorchestrate.mintlify.app/cli/configuration#command-permissions).

To open it from another device on the local network, such as a phone, listen on
every address and ask for a token:

```bash
export CONSOLE_TOKEN="choose-a-long-secret"
pyorchestrate-web --host 0.0.0.0 --enable-auth --auth-token-env CONSOLE_TOKEN
```

Then open `http://<address of this computer>:8000` on that device, or add
`--allowed-host` with the name you want to use in place of the address. It is read only
unless you add `--allow-control`. HTTP does not encrypt the token, so do this only
on a network you trust.

`pyorchestrate-mcp` exposes the orchestrator to AI applications
over the Model Context Protocol, each capability of a Service as a tool (requires the
`mcp` extra).

→ [CLI reference](https://pyorchestrate.mintlify.app/cli/index) ·
[Web interface](https://pyorchestrate.mintlify.app/cli/web-interface) ·
[MCP server](https://pyorchestrate.mintlify.app/cli/mcp-server) ·
[Capabilities](https://pyorchestrate.mintlify.app/learn/agents/capabilities)

* * *

## Contributing

Bug reports, feature requests and pull requests are welcome. Read
[CONTRIBUTING.md](https://github.com/giulio333/PyOrchestrate/blob/main/CONTRIBUTING.md) first: it covers the development
environment, the checks CI runs and how the documentation is built. Everything
in this repository is written in English, apart from the Italian version of the
documentation.

## License

PyOrchestrate is released under the [MIT License](https://github.com/giulio333/PyOrchestrate/blob/main/LICENSE).
