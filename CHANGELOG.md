# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

- **Breaking:** the web console and the MCP server change something only if
  `allowed_commands` names them. It takes a value for each client, `cli`, `console` and
  `mcp`, and so does `orchestrator.commands.allow` in a manifest. A client that is not named
  has what the CLI has, without `scale_workload`, `cancel_job`, `run_job`, `apply_manifest`,
  `shutdown` and `invoke-control`. The CLI and your scripts are as before. If you start
  `pyorchestrate-web` or `pyorchestrate-mcp` with `--allow-control`, name the client too:

  ```yaml
  # Before
  commands: {allow: development}
  # After
  commands: {allow: {cli: development, console: development}}
  ```

  In Python it is `allowed_commands={"cli": "development", "console": "development"}`. See
  [Command Permissions](https://pyorchestrate.mintlify.app/cli/configuration#command-permissions).

- `pyorchestrate commands` shows what the CLI, the web console and the MCP server may do, in
  a column each. The `commands` command is allowed to every client, and its answer has two new
  fields: `client`, who it is for, and `clients`, with the commands of each.

- A refused command says to which client, and where to change it, in place of the list of the
  commands that are allowed.

## [0.4.0a1] - 2027-01-02

- **Breaking:** PyOrchestrate is on PyPI, as `pyorchestrate-framework`: install it with
  `pip install pyorchestrate-framework` or `uv add pyorchestrate-framework`, and an extra with
  `"pyorchestrate-framework[web]"`. You import it as `PyOrchestrate`, as before. The messages
  about a missing extra and the projects of `pyorchestrate create` name it, where they gave
  the address of the repository. The old name no longer installs from the repository: in a
  project with `PyOrchestrate @ git+https://...`, uninstall `PyOrchestrate`, then replace that
  dependency with the new name.

- An official Docker image, `ghcr.io/giulio333/pyorchestrate`, with PyOrchestrate and all its
  extras, for Intel and ARM. A project runs in it with `FROM` and `COPY . .`, and no Python to
  install. `latest` is the last version released, and each version has its number as a tag. See
  [Docker](https://pyorchestrate.mintlify.app/learn/introduction/docker).

- `pyorchestrate run` takes `--gateway-host`, the address the HTTP gateway of a manifest
  listens on: `127.0.0.1`, as before, when it is left out. With `0.0.0.0` the Routes can be
  called from outside a container, or from other machines. See
  [Run from a YAML manifest](https://pyorchestrate.mintlify.app/cli/configuration#run-from-a-yaml-manifest).

- **Breaking, security:** `pyorchestrate-web` answers only to addresses, `localhost` and the name
  in `--host`. With any other name, a site could use the console through your browser. Behind a
  proxy that keeps the `Host`, add `--allowed-host console.example.com`. See
  [Host Names](https://pyorchestrate.mintlify.app/cli/web-interface#host-names).

- `pyorchestrate-web --auth-token-env VARIABLE` reads the token from the environment: the one in
  `--auth-token` is in the list of processes, where every user of the machine can read it.

- **Breaking, security:** the answers of `ps`, `GET /api/agents` and the MCP tool `list_agents`
  have no `config` field any more: it had every value of the `Config` of each agent, passwords
  included. See [`ps`](https://pyorchestrate.mintlify.app/cli/runtime-commands#ps).

- **Security:** the traceback of a logged exception no longer has the values of the variables, in
  the log file and on the console. Look for secrets in the log files you kept. See
  [Logging](https://pyorchestrate.mintlify.app/learn/config_and_validation#logging).

- `DeploymentSpec` and `JobSpec` take a `description`, and so do the Deployments and Jobs of a
  manifest: what the workload is for, for whoever reads it. The web console shows it on the
  page of the workload and edits it on the Manifest page, `pyorchestrate workload-status`
  prints it, and the snapshots and the answer of `capabilities` have it. The MCP server gives
  it to the model with the workloads and with each capability, which tells apart two Services
  whose workloads run the same class. A new description restarts nothing. See
  [Say what a workload is for](https://pyorchestrate.mintlify.app/learn/orchestrator/deployments#say-what-a-workload-is-for).

- On Windows the `cd` that `pyorchestrate create` suggests works in the command prompt too, for
  a project inside another directory. It had single quotes, which the prompt does not know.

- On Windows Ctrl+C ends `Orchestrator.join()`, and the `with` block of an orchestrator. The
  main program did not notice it, and went on until it was killed.

- On Windows a command whose output nobody reads any more, as in
  `pyorchestrate logs | select -First 1`, ends silently with exit code 1, as on Linux and
  macOS. It ended with a traceback and exit code 120.

- On the Manifest page of the web console each resource is one line, with its agent, its
  replicas and the values it sets, and opens in its place. The line follows the draft and
  says `Added`, `Edited` or `Refused`. A resource opens by itself when a value in it is
  refused, when you add it in the form, and when you go to it from **On this page** or from
  the list of changes. Closing it keeps what you typed. The button that removes it is inside,
  and says what it removes, as **Remove Deployment**. See
  [Edit the Running Configuration](https://pyorchestrate.mintlify.app/cli/web-interface#edit-the-running-configuration).

- The columns of the Map in the web console have only what is connected: a workload with a
  Service, with values from a ConfigMap or with a call in its code. The rest is in a compact
  list below, **Not connected**, with its number. The ConfigMaps that no workload uses are
  there too: they were drawn beside a workload they had nothing to do with. With 23 workloads
  the page is about 1500 pixels high, where it was 2600. The sentence at the bottom is no
  longer hidden while the capabilities of a workload are open. See
  [Map](https://pyorchestrate.mintlify.app/cli/web-interface#map).

- In the web console, from a workload on the Overview to its page, the old page leaves before
  the new one comes, where the two were read one over the other. The name goes to the title
  without a jump and stays sharp, and the header does not fade. **Back** and **Forward** of the
  browser bring every page to where it was left, and a page opened from a link starts from its
  top.

- `examples/projects/back_office/` is a busy scene to explore in the web console: 15
  Deployments and 8 Jobs, with calls between agents, an HTTP gateway, a workload that keeps
  failing, Jobs that fail or try again, a scale and a rollout.

- On Windows the program of a `ProgramProcessAgent`, with what it started, ends when the
  process of its agent ends, also by force. The program could go on after a shutdown that had
  terminated its agent, with nobody to stop it. See
  [ProgramAgent](https://pyorchestrate.mintlify.app/learn/agents/built-in-agents/programagent#process-or-thread).

- On Windows the last messages of a process agent, such as its last reported state, are no
  longer lost when it ends before the orchestrator has read them. Nothing told of the loss.

- A thread agent releases its log file after `on_close()`, even if it finishes
  after the stop timeout. Every finished Job in a thread left its file open,
  until the orchestrator reached the system limit on open files. Agents that
  share a file keep it open until the last one finishes.

- In the web console a Deployment that keeps failing says `Failing`, with the reason, on the
  Overview, on the Map and on the page of its agent class. It said `Ready` whenever its
  replicas were up between two failures, and `All workloads are fine` when the pause before
  a retry had got to five minutes. The line under the title of the Overview tells of every
  workload with an open failure, not only of the latest, and each name is a link. See
  [Overview](https://pyorchestrate.mintlify.app/cli/web-interface#overview).

- The Overview of the web console has one row for each workload, with its state and its runs,
  in place of a timeline and of a column that listed the same workloads twice. What failed
  comes first, under **Needs attention**, with the whole reason. Every workload has its lines,
  where the page drew 40 at most. See
  [Overview](https://pyorchestrate.mintlify.app/cli/web-interface#overview).

- A small drawing beside the title of the Overview shows the whole system over the time range:
  how many agents ran and when some failed, with the worker slots in use, the failures and the
  changes in words. The title tells the moment under the pointer, a finger or the arrow keys.
  It takes the place of **Latest events**, whose list is in History, and of the bar of the
  worker slots. The time range is chosen beside the times, and stays in sight with them. See
  [Overview](https://pyorchestrate.mintlify.app/cli/web-interface#overview).

- The page of a Deployment in the web console says why it failed, how many times in a row and
  since when. In History the failures one after the other for the same reason are one line, as
  `checkout failed 20 times since 22:03`, that opens on each attempt. See [History](https://pyorchestrate.mintlify.app/cli/web-interface#history).

- The web console is easier to read. The replicas of thread agents have no columns that said
  `Not measured` for each. The Logs show the whole name of a workload. In the Manifest an empty
  field says `Class default` in itself, and the ConfigMap is beside the field. Buttons with
  nothing to send are light, the header marks the page that is open, and a Job on the Map
  shows its progress as a ring. The Agents page leads to the Map in place of the table **How
  they are connected**.

- `ConsumerProcessAgent` and `ConsumerThreadAgent`, a new template for an agent that waits
  for messages and handles them one at a time. You write `receive(timeout)` and
  `handle(message)`. The agent can be stopped while it waits, where one that called `recv()`
  in `cycle()` was terminated after `agent_stop_timeout`, without `on_close()`. An exception
  in `handle()` is logged and does not stop the agent, and `done()` and `failed()` tell the
  source how a message ended. See
  [ConsumerAgent](https://pyorchestrate.mintlify.app/learn/agents/built-in-agents/consumeragent).

- `recv()` of the ZeroMQ plugins, and `recv_multipart()` of `ZeroMQRouterDealer`, take a
  `timeout` in seconds: `recv(timeout=0.5)` returns `None` when nothing arrives in time, and
  0 does not wait. Without it they are as before. A plugin of yours that extends
  `ZeroMQSocketPlugin` and has a `recv(blocking)` of its own works as before too, but a type
  checker asks it to take `timeout`. See
  [Wait for a message](https://pyorchestrate.mintlify.app/learn/agents/plugins/communication-plugins#wait-for-a-message).

- A program that is not written in Python runs as an agent: extend `ProgramProcessAgent` or
  `ProgramThreadAgent` and return the program and its arguments from `command()`. What it
  prints goes to the log of the agent, an exit code other than 0 fails the attempt with the
  code in `reason`, and a stop ends the program with the processes it started. See
  [ProgramAgent](https://pyorchestrate.mintlify.app/learn/agents/built-in-agents/programagent)
  and `examples/single_file/agents/example_program_agent.py`.

- `AsyncProcessAgent` and `AsyncThreadAgent` are for libraries that use `async`. The work goes
  in `async def routine()`; `setup()`, `on_close()` and the capabilities are `async def` too,
  and all of them run in one `asyncio` event loop, where `call_service()` and
  `wait_for_stop()` are awaited. When the agent is asked to stop, `routine()` is cancelled and
  `on_close()` closes what `setup()` opened. `example_thumbnails.py` shares a long list of
  work among several processes with it. See
  [AsyncAgent](https://pyorchestrate.mintlify.app/learn/agents/built-in-agents/asyncagent).

- An agent that is stopped while its `call_service()` waits for a free replica is recorded as
  cancelled, as one stopped during the call already was. It was recorded as failed, with
  `CapabilityError: The calling agent is stopping`.

- **Breaking**: the CLI has a new look, the same for every command, with the words and the
  colors of the web console: a color only tells a state. `status` answers what is going on,
  with the failure that matters most and every Deployment and Job, and `status NAME` shows a
  workload too. `workloads`, `workload-status`, `scale`, `cancel` and `run-job` no longer
  print raw JSON as a table. A program that reads the text of a command has to be changed:
  use `--format json`, which is as it was. In a pipe there are no colors, and nothing is cut.
  `rich` is a new dependency of the package. See
  [Runtime commands](https://pyorchestrate.mintlify.app/cli/runtime-commands).

- `pyorchestrate logs` shows what the agents write, of all of them or of one workload:
  `--follow` goes on with the new lines, `--level` and `--grep` choose them. As for the Logs
  page of the web console, among the presets only `development` allows it. See
  [`logs`](https://pyorchestrate.mintlify.app/cli/runtime-commands#logs).

- **Breaking**: `pyorchestrate run` shows on stderr what the agents write and what goes wrong,
  without the messages of the framework below `WARNING`: `--verbose` shows them, and the log
  files still have them all. On a terminal it also says what it starts, and when each workload
  gets ready, ends or fails. In a pipe stdout still has only `Manifest started`. A program
  started with Python writes as before. See
  [Run from a YAML manifest](https://pyorchestrate.mintlify.app/cli/configuration#run-from-a-yaml-manifest).

- **Breaking**: without `--socket` the CLI takes the address from the variable
  `PYORCHESTRATE_SOCKET`, then from the `orchestrator.yaml` of the current directory, and only
  then `tcp://127.0.0.1:5555`: a line on stderr tells when a mistake in that file, or PyYAML
  that is missing, is the reason. When no orchestrator answers it says so in about a second,
  not ten, with where the address came from and what to do. One that is starting is waited for
  as long: after `pyorchestrate run &` a script may need a pause. See
  [Which orchestrator](https://pyorchestrate.mintlify.app/cli/runtime-commands#which-orchestrator).

- `pyorchestrate` alone lists the commands by purpose, with the next step for the current
  directory, and the help of a command starts from examples. A misspelled command, workload,
  Service or class gets the closest name, and a command that lacks a name lists those there
  are.

- `pyorchestrate completion bash|zsh|fish` completes commands, options and the names of what is
  running with Tab. See
  [Complete with Tab](https://pyorchestrate.mintlify.app/cli/index#complete-with-tab).

- `status`, `ps` and `workloads` take `--watch`, which shows them again every 2 seconds.
  `stats` is redrawn in its place without clearing the terminal, and ends when the
  orchestrator refuses it.

- The orchestrator logs an error when a process agent ends without saying why, as when it is
  killed for lack of memory:
  `Agent 'x' failed: Process exited unexpectedly with exit code -9`. Only the history had it.
  A SIGTERM sent to all the processes at once, as systemd does by default, gives one for each
  process agent too. See
  [Classification](https://pyorchestrate.mintlify.app/advanced/orchestrator-internals/runtime-monitor#classification).

- On Linux a process agent takes 6 open files in the orchestrator, where it took 2: its
  messages, its final outcome and its logs have a way of their own each, so an agent that
  is killed while it writes stops nobody. With 1024 files, the usual limit there, there
  is room for about 150 process agents. On macOS an agent takes 12, because the
  semaphores of its 6 events count as open files too: with 256, the usual limit there,
  there is room for about 18. One more fails to start with `Too many open files`: raise
  the limit with `ulimit -n`. It is one file less with `enable_command_interface=False`,
  which does not collect the logs. See
  [The line of an agent](https://pyorchestrate.mintlify.app/advanced/utilities/message-transport#the-line-of-an-agent).

- The process agents of an orchestrator that dies stop by themselves, where they went on
  working with nobody to stop them. It happened when the orchestrator was ended by
  `SIGKILL`, or by a `SIGTERM` or `SIGHUP` that the program does not handle. Each agent
  notices within about a second and stops: `on_close()` runs and its plugins are
  finalized, while `on_stop()` does not run. One that has not stopped after
  `agent_stop_timeout` is ended. The same goes for the agents of a `PoolProcessAgent` that
  dies. An agent started without an orchestrator goes on as before. See
  [When the orchestrator dies](https://pyorchestrate.mintlify.app/cli/configuration#when-the-orchestrator-dies).

- `LoggerFactory.set_defaults(to_file=False)`, called before the orchestrator is created, turns
  the log files off, for the orchestrator and for all its agents: nothing is written on disk
  and no `logs` directory is created. The messages still go to the console and to the Logs
  page of the web console. See
  [Without log files](https://pyorchestrate.mintlify.app/learn/config_and_validation#without-log-files)
  and `examples/single_file/orchestration/example_without_log_files.py`.

- The message of the HTTP gateway about the missing `web` extra gives the command that
  installs it, as those of `PostgreSQLPlugin`, of the YAML manifests and of the Manifest
  page do.

- An agent can show how its work is going: `self.report_state(QueueState(pending=42))` takes
  an instance of a dataclass with plain fields, and `Annotated[int, "text"]` describes one.
  It can be called at every step of a loop: at most one state per second is sent, the last
  one. The last state stays after a crash, marked as ended, until the replica starts again.
  See it in the web console, on the page of the workload, where the name of a field shows its
  description under the pointer, on focus or at a tap, or read it with
  `Orchestrator.reported_state()`, `pyorchestrate reported-state`,
  `GET /api/reported-state` or the `reported_state` tool of the MCP server. Every preset
  allows the new `reported_state` command: add it to a set of `allowed_commands` of your own.
  See [Reported state](https://pyorchestrate.mintlify.app/learn/agents/reported-state) and
  `examples/single_file/agents/example_reported_state.py`.

- **Breaking:** what a process agent sends from `on_stop()` with `report_progress()` or
  `send_message()` no longer arrives when the orchestrator stops the agent: send it from
  `on_close()`. A warning on the console says so, the first time for each attempt.
  `on_stop()` runs there on a copy of the agent, in the process of the orchestrator, and
  its message could land in the middle of a large answer of a capability: the orchestrator
  logged `Unreadable message of an agent`, and the caller got
  `CapabilityError: agent terminated during the call`. Thread agents can still send from
  `on_stop()`. See
  [on_stop](https://pyorchestrate.mintlify.app/learn/agents/built-in-agents/baseagent#on_stop).

- The command interface answers `400`, with the reason, to a message it cannot read: one
  that is not JSON, or has no `sender`, `event_name` or `payload`. It dropped it, and the
  client waited for its whole timeout. A request without a `command` gets `400` too, no
  longer `0`. A client may use a ZeroMQ REQ socket, whose requests were dropped as well.
  See [Error handling](https://pyorchestrate.mintlify.app/advanced/orchestrator-internals/command-interface#error-handling).

- **Breaking:** `Orchestrator.Config.check_interval` works above 0.05 seconds. A higher
  value was ignored, and the agents were checked every 0.05 seconds. The default is now
  `0.05`, no longer `1`, so nothing changes for code that does not set it. Code that sets
  a higher value sees its agents end later, and with that the release of their worker
  slots, retries, rollouts, the workloads that depend on them and `join()`: remove the
  setting to keep the timing you had. `shutdown()` does not wait for the interval. See
  [The interval between checks](https://pyorchestrate.mintlify.app/advanced/orchestrator-internals/runtime-monitor#the-interval-between-checks).

- `ZeroMQPushPull` ignored the `hwm` of a PUSH socket, which kept the default of 1000
  messages. A producer that passes `hwm` now stops at that limit: `send()` blocks, or
  raises `zmq.error.Again` with `blocking=False`. See
  [Backpressure](https://pyorchestrate.mintlify.app/learn/agents/plugins/zeromqpushpull/zeromqpushpull#backpressure).

- **Breaking:** the answers of `ps`, `status NAME` and `stats` have no `in_queue` field any
  more, nor the table of `ps` an `In Queue` column: it was always false. How many replicas of
  a workload wait for a slot is `queued`, in `pyorchestrate workloads`. The same field is gone
  from `GET /api/agents`, `GET /api/agents/{name}` and `GET /api/orchestrator/stats`, and
  from the `list_agents`, `agent_status` and `stats` tools of the MCP server.

- **Breaking:** `pyorchestrate history-stats` refuses `--last`, `--type` and `--after-seq`,
  which it took without using them: its counters are totals since the start. `--agent` stays,
  and `history` keeps them all.

- **Breaking:** `history_payload_bytes` counts bytes, as its name says, and no longer
  characters: a value with accented letters is cut earlier, between two characters. The
  least is `7`, room for one character and the `...` that ends a cut value: with less,
  the orchestrator raises `ConfigValidationError`. With `1` or `2` nothing was cut. See
  [EventStore Configuration](https://pyorchestrate.mintlify.app/advanced/orchestrator-internals/event-bus#eventstore-configuration).

- The help of `pyorchestrate-mcp --allow-control` names what it allows: scaling Deployments,
  cancelling Jobs and running them. The `stats` tool of the MCP server no longer says that
  it measures the orchestrator: it measures the agents.

- **Breaking:** `AgentEntry.start_cancel_requested` is gone. Nothing read it: whether an
  agent is being stopped is in its `state`.

- Without `--enable-auth`, the schema of the web API and its `/docs` page no longer show an
  optional `token` in the query of twelve endpoints. Nothing read it: a token goes in the
  `Authorization` header.

- A workload can wait for the ones it needs: `depends_on=["db", "migrate"]` in a
  `DeploymentSpec` or a `JobSpec`, `dependsOn` in a manifest. It starts when a Deployment
  has a ready replica and a Job has succeeded once, whatever the order they are applied in,
  and meanwhile it takes no worker slot and uses no attempt. A Job that waits for a Job that
  failed or was cancelled fails at once, so `join()` returns; a Deployment goes on waiting.
  Cycles are refused. The snapshot of a workload, the CLI and the MCP server tell
  `depends_on` and `waiting_for`, with the reason. The web console says what a workload
  waits for, and **Depends on** in the **Manifest** page edits it. `pyorchestrate apply`
  creates new Services before the Deployments, so that a replica finds the Service it
  calls, and `--wait` tells what a Deployment waits for. The example
  `example_dependencies.py` takes the place of `example_readiness_barrier.py`. See
  [Dependencies](https://pyorchestrate.mintlify.app/learn/orchestrator/dependencies), a
  new page.

- A `PeriodicAgent` with a `limit` ends right after its last run. It waited one more
  `execution_interval` first: meanwhile its Job stayed open, the workloads that depend on
  it did not start, its worker slot was taken and `join()` did not return. The time between
  two runs does not change. **Breaking** for a `PoolAgent` with a `limit`, which follows the
  same rule: it closes, and stops the children still running, one interval earlier, and
  with `limit=1` as soon as it has applied them. Add 1 to `limit` to give them the same time
  as before. See
  [PeriodicAgent](https://pyorchestrate.mintlify.app/learn/agents/built-in-agents/periodicagent#sequence-diagram)
  and [PoolAgent](https://pyorchestrate.mintlify.app/learn/agents/built-in-agents/poolagent).

- `call_service` has no `allow_side_effects` any more: an agent may call every capability,
  those declared with `side_effects=True` too. The permissions of the CLI, the MCP server
  and the HTTP gateway do not change. No released version has `call_service`; in code
  written against `main`, remove the argument. See
  [Permissions](https://pyorchestrate.mintlify.app/learn/agents/capabilities#permissions).

- **Breaking:** a capability that returns `NaN` or an infinity, alone or inside a list, a
  dict or a dataclass, fails with a `500` that names the place, such as
  `'result.mean': nan is not a finite number`: JSON has no such numbers. The call counted
  as successful, then the web console answered `500` without a reason and
  `pyorchestrate invoke --format json` printed text that is not JSON. An agent that calls it
  with `call_service` received the number, and gets the error too. The HTTP gateway still
  answers `invocation_failed`, and the history has the reason. When there is no value to
  give, declare `float | None` and return `None`. The arguments of `pyorchestrate invoke`
  are checked in the same way, with a `400`. See
  [Supported types](https://pyorchestrate.mintlify.app/learn/agents/capabilities#supported-types).

- Every public name has one import path, without `core`. `PyOrchestrate.agent` has the agent
  classes, `capability` and the errors, `PyOrchestrate.plugins` the plugins and
  `check_plugin`, `PyOrchestrate.config` the logger and validation settings.
  `OrchestratorEvent` and `OutcomeKind` can be imported from `PyOrchestrate`. The paths
  under `PyOrchestrate.core` still work, but are internal and may change in any release.
  `pyorchestrate create` writes the new paths. See
  [Imports](https://pyorchestrate.mintlify.app/learn/introduction/imports), a new page.

- Assigning to a field of a `Config` after passing it to the constructor was ignored: with
  `config = MyAgent.Config(url="a")` and then `config.url = "b"`, the agent ran with `a`. The
  last value set now wins, in a `Plugin` container too. **Breaking** in some rare cases. When
  the `__init__` of a `Config` assigns a field after `super().__init__(**kwargs)`, that value
  wins over the argument. An argument with the name of a property goes to its setter, and
  raises `AttributeError` when the property is read-only: it hid the property. An argument
  that starts with `_` is not in `to_dict()` any more, nor in `pyorchestrate ps`. When a
  `Plugin` container has an `__init__` of its own, the plugins that only the arguments add
  start before those it assigns after `super().__init__(**kwargs)`. See
  [How it works](https://pyorchestrate.mintlify.app/learn/config_and_validation#how-it-works).

- **Breaking**: a misspelled setting is an error, no longer accepted and ignored. The `Config`
  of an agent or of an orchestrator raises `TypeError` for an argument that neither its class
  nor a base declares: `unknown setting 'max_worker', did you mean 'max_workers'?`. If you
  pass a field of your own, declare it in the class, with a default or only with its type:
  `url: str`. An unknown name in a set of `allowed_commands` raises `ValueError` when the
  orchestrator is created; it was dropped from the set. See
  [Built-in vs User-Defined Attributes](https://pyorchestrate.mintlify.app/learn/config_and_validation#built-in-vs-user-defined-attributes).

- `Orchestrator` takes its settings as arguments: `Orchestrator(max_workers=50)` is
  `Orchestrator(Orchestrator.Config(max_workers=50))`. **Breaking**: any other argument is a
  `TypeError`, and so are settings together with `config`. They were accepted and ignored, as
  attributes of the orchestrator that nothing read.

- Type checkers know the arguments of a `Config`: mypy and Pyright report a name that does
  not exist and a value of another type, and editors suggest the settings. Nothing changes
  at runtime. A setting that you pass to the constructor needs its type to be recognised,
  `directory: str = "/tmp"`, and one with only a type has to be passed. See
  [How it works](https://pyorchestrate.mintlify.app/learn/config_and_validation#how-it-works).

- A capability can tell an expected error from a bug: raise a `ServiceError`, or a subclass
  with a `reason` of its own such as `out_of_stock`, with a message and optional JSON
  `data`. The caller of `call_service` catches a `ServiceError` and reads `error.reason`
  and `error.data`; one that an agent does not catch goes on to its own caller as it is.
  `pyorchestrate invoke`, the HTTP gateway (`422`, `capability_error`), the MCP server and
  **Try it** in the web console give the same three parts. `errors=[...]` in `@capability`
  lists the errors to expect, shown by the CLI, the gateway, the MCP server and the
  console, and the Agents pages give a tip when one is missing. Any other exception is
  still a `500` with the same text. Every response of the command interface has two more
  fields, `reason` and `error_data`, `null` when there is no expected error. See
  [Expected errors](https://pyorchestrate.mintlify.app/learn/agents/expected-errors), a
  new page.

- The hooks of an agent do not have to call `super()` any more. The timer of a
  `PeriodicAgent` and the inner orchestrator of a `PoolAgent` are made by
  `super().setup()` or, without it, right after `setup()`, and the children of a pool are
  stopped even if its `on_close()` fails. Agents that call `super()` work as before,
  wherever the call is. `pyorchestrate agents` and the web console no longer report
  `super-not-called`. See
  [Lifecycle hooks](https://pyorchestrate.mintlify.app/learn/agents/lifecycle#lifecycle-hooks).

- An agent has two names for its stop: `self.stopping` tells whether it was asked to stop,
  and `self.wait_for_stop(timeout)` waits for that. They take the place of
  `self.control_events.stop_event`, which still works. **Breaking** for an agent with an
  attribute called `stopping`: assigning to it raises `AttributeError`, so rename it.

- The history records every call to a Service, made by an agent, a Route, the CLI, an AI
  client or the console: who called what, how it ended and how long it took. The arguments of
  agents and Routes are not kept. The calls have a space of their own, the new setting
  `history_max_calls` (5000, `0` for none), so they do not push out the events of the agents.
  `pyorchestrate history --no-calls`, `calls=false` over HTTP and in the MCP tool leave them
  out, and the History page of the console reads them when the type `CAPABILITY_INVOKED` is
  chosen. In that event `source` and `caller` take the place of `client`. See
  [History](https://pyorchestrate.mintlify.app/learn/agents/capabilities#history).

- `with Orchestrator() as orchestrator:` starts the orchestrator and, when the block ends,
  waits as `join()` does. If an exception leaves the block the agents are stopped, and it
  goes on. A program with a Deployment stays in the block until Ctrl+C, or until it calls
  `shutdown()`. The project made by `pyorchestrate create` uses it, in its test too. See
  [Start and stop](https://pyorchestrate.mintlify.app/learn/orchestrator/index#start-and-stop).

- `Orchestrator.wait(name, timeout)` waits until a Job has ended or all the replicas of a
  Deployment are ready, and returns the snapshot. When the time is over it raises
  `TimeoutError` with the reason, such as `ConnectionError: db down`. It takes the place of
  a loop that looks at `workload(name)`. See
  [Manage workloads](https://pyorchestrate.mintlify.app/learn/orchestrator/index#manage-workloads).

- `apply()` on an orchestrator that has not started says to call `start()` or to use a `with`
  block. It said `Workload admissions are not open`.

- The Map tells the calls that end with an error: for 5 seconds the line is red, with `✕` and
  how many failed, or amber, with `!` and how many ended with an expected error. The sentence
  of each part keeps the numbers and the last message, and the page of a workload has them
  under each capability. Calls interrupted because an agent was stopped, scaled or updated
  are not counted. In the answer of the `connections` command each of the `calls` has
  `expected` and `failed`, with the count, the time and the message of the last one, or
  `null`: it no longer gives names only, so keep secrets out of the text of an exception. See
  [Map](https://pyorchestrate.mintlify.app/cli/web-interface#map).

- In the web console, the heading of the Map keeps the keyboard focus when the connections
  arrive or the page changes what it shows. It was lost, so a screen reader or the keyboard
  started again from the top of the page.

- In the web console, a page opened before the first reading of the orchestrator gives the
  keyboard focus to its heading: it was lost with the "Connecting" page.

- **Breaking**: `pyorchestrate create` makes a project that runs at once, with an agent,
  a plugin and a test to start from. It asks for the name, a YAML manifest or a Python
  script, the kind of the first agent, the HTTP gateway, what the CLI may do and which
  extra files to add; each answer can be an argument, and `--yes` takes the defaults. It
  no longer makes `models/` and `configurations/`, and makes `starter.py` only with
  `--template python`. `CLIConstants.STARTER_TEMPLATE` and `ProjectCommand` are gone.
  Existing projects do not change. See
  [Project structure](https://pyorchestrate.mintlify.app/learn/introduction/project-structure),
  a new page.

- In the web console, the rest of a docstring keeps its indentation when a line wraps on a
  narrow screen, and text between backticks is shown as code instead of with the backticks.

- `pyorchestrate run`, `validate` and `apply` read `orchestrator.yaml` when `-f` is not
  given, and `run` and `validate` take the agents from `agents` when `--agents` is not
  given. Inside a project with these names, `pyorchestrate run` is enough. When one of
  them is missing, the error says which option to pass.

- `--agents` of `pyorchestrate validate` and `run` takes a package with one file per
  agent: the manifest can name the classes that its `__init__.py` imports from its own
  files. Before, only `package:ATTRIBUTE` worked.

- The header of the web console shows the PyOrchestrate version of the orchestrator
  next to its address, and both versions when `pyorchestrate-web` runs another one.
  The `commands` command answers with `version`, and `/api/console` has
  `orchestrator_version`.

- The web console shows what each workload offers. On the Map the names of its
  capabilities are under it, and pointing at it lists them. The page of a workload
  and the page of an agent class have a **Capabilities** section with the arguments,
  the shape of the result, the side effects and the timeout of each one; on a workload
  also the HTTP Routes, when it was last called and **Try it**, which calls it from a
  dialog with `--allow-control` and the `invoke` permission. `DescribedCapability`, and so the
  `agent_classes` command, have `input_schema` and `output_schema`.

- A manifest takes `orchestrator.logger`, with `level` and `filename`: the
  settings of the orchestrator's own log, as `logger_config` in
  `Orchestrator.Config`. The agents keep their own. It also takes
  `orchestrator.logs.collectLevel`, as `logs_collect_level`.

- The wait before a failed Job or Deployment is tried again still starts at 1
  second and doubles, but now goes up to 5 minutes instead of 30 seconds. An attempt that stayed ready for 10 minutes starts
  the wait again from 1 second.

- On the Manifest page of the web console, the menu of **Take from a ConfigMap**
  starts from the first value, and no longer lists "Pick a value of a ConfigMap"
  as if it were one.

- `check_plugin()`, in `PyOrchestrate.core.plugins.testing`, checks from a test
  that a plugin of an agent follows the rules every one follows. See
  [Writing a plugin](https://pyorchestrate.mintlify.app/learn/agents/plugins/writing-a-plugin),
  a new page.

- The ZeroMQ socket plugins take `required=True`, as `PostgreSQLPlugin` does, and
  have `available`, which says whether the socket is open. Before, a required
  socket plugin needed a subclass, which still works. See
  [When a plugin cannot start](https://pyorchestrate.mintlify.app/learn/agents/plugins/communication-plugins#when-a-plugin-cannot-start).

- A subclass of `PostgreSQLPlugin` that sets `required = True` is now required.
  The argument, `False` when left out, used to override it.

- `PostgreSQLPlugin` can be imported from `PyOrchestrate.core.plugins`.

- `apply()` accepts a plugin that has no attributes of its own, such as one that
  only defines `initialize()` and `finalize()`. It was refused with `contains an
  unsupported value`.

- On the Manifest page of the web console, the form that adds a resource or a value
  is closed until you press its button, such as **Add Job**, and **Cancel** closes it
  again. An empty "New Job" form is no longer mistaken for a Job that exists.

- A failure names the class of its exception in the terminal, such as
  `KeyError: 'host'` instead of `'host'`, and so does the `reason` of an error
  raised in `__init__()`.

- **Breaking:** `TerminateProcess` is removed. The framework never handled it:
  raising it failed the attempt like any exception.

- **Breaking:** `RecoverableException` is removed. Catch in `cycle()` or `runner()`
  what the agent should survive, with `try` and `except`. `LoopingAgent.safe_cycle()`,
  which only caught it, is removed too.

- **Breaking:** a Job makes no further attempt after a `NonRecoverableException`,
  however many it has left. It used to be tried again like after any exception. See
  [Errors and exceptions](https://pyorchestrate.mintlify.app/learn/agents/errors).

- ZeroMQ plugins work with `apply()` again: since workloads became declarative,
  every socket plugin was refused with `plugin must support spawn` or `contains an
  unsupported value`. A plugin now creates its `zmq.Context` when it is first used,
  and `finalize()` also cleans up after an `initialize()` that failed. A plugin you
  have already initialized, or one holding a `context=` of yours, is refused by
  `apply()` with the reason. **Breaking:** `plugin.socket` raises after
  `finalize()`; it used to return the closed socket.

- The web console reads the orchestrator every second, instead of every two.

- A Job can say how far it got with `self.report_progress(percent)`. The web console
  shows the percentage in the list of Jobs and on the page of the Job, and
  `WorkloadSnapshot.progress` holds it, also in `workload-status` and in the answers of
  `/api/workloads`. See
  [Report progress](https://pyorchestrate.mintlify.app/learn/orchestrator/jobs#report-progress).

- **Breaking:** declare configuration rules with `@check` on `Config` methods
  that return a boolean. Move each rule from a `Config.validate()` override to
  its own decorated method. Rules are inherited automatically. Remove imports
  of `ValidationResult` and `ValidationSeverity` when migrating. Built-in numeric
  range checks reject `NaN`. See
  [Configuration and Validation](https://pyorchestrate.mintlify.app/learn/config_and_validation#custom-validation).

- **Breaking:** without a `log_path`, the log files go to `logs` in the working
  directory. They used to go next to the package, in `site-packages/logs` once it was
  installed, and where that is not writable `Orchestrator()` failed with a
  `PermissionError`. The files already there are not moved. To choose the directory,
  call `LoggerFactory.set_defaults(log_path=...)` before you create the orchestrator. See
  [Logging](https://pyorchestrate.mintlify.app/learn/config_and_validation#logging).

- **Breaking:** Start the engine before applying `DeploymentSpec` or `JobSpec`
  with an `AgentTemplate`. The workload controller replaces per-agent
  registration, startup ordering, and individual start/stop commands.
  Use `workloads`, `workload-status`, `scale`, and `cancel` to operate workloads.
  `PoolAgent.Config.workloads` declares the inner engine's Jobs and Deployments.

- **Breaking:** each agent speaks with its orchestrator on a line of its own, with a small
  class for each message. `MessageChannel`, which all the agents shared and which carried
  the commands of the clients too, is gone. The protocol of those commands does not change.
  Only code that uses these internals has to change:
  - `send_message()` takes one of the classes of `PyOrchestrate.core.messages`. A heartbeat
    written by hand becomes `self.send_message(Heartbeat())`. Anything else, a
    `ServiceMessage` included, is logged with a warning and ignored. What cannot be pickled
    raises: it used to print a traceback, lose the message and go on.
  - The constructor of an agent takes `link` instead of `msg_channel`, which now raises a
    `TypeError`. An agent class that writes its own `__init__` and names `msg_channel` has to
    rename it, or to accept `**kwargs` and pass them on.
  - `BaseAgent.msg_channel` is gone: use `send_message()`. An agent that you create
    without an orchestrator drops what it sends, where it used to make a channel that you
    could read. `Orchestrator.msg_channel` is an `AgentHub`, which has no `send()`.
  - `AgentEvent` is gone. `OrchestratorEvent`, the one for `register_event()`, stays as it
    is.
  - `BaseAgent.on_message()` is gone. Nothing called it, so an override did nothing.
  - An agent can no longer send an `agent_error` by itself. Raise an exception to end the
    attempt, which publishes `AGENT_ERROR` as before, or write the problem with
    `self.logger.error()` and go on.
  - `MessageRouter` refuses the messages of an attempt that is not the active one of its
    agent, without exceptions, and has lost `mark_agent_terminated()`,
    `is_agent_terminated()`, `get_terminated_agents()` and `reset_termination_state()`.
  - To send a command from your own code, use `PyOrchestrate.client.request`. Under it,
    `CommandServer` and `CommandConnection` take the place of
    `MessageChannel("zmq_router")` and `MessageChannel("zmq_dealer")`, and
    `CommandInterface.handle_command()` takes the identity of the client together with its
    request. `messaging.DEFAULT_ZMQ_ADDRESS`, the default address of `MessageChannel`, is
    gone: both classes need an address. Between two threads or processes of your own, use
    `queue.Queue` or `multiprocessing.Queue` in place of the other two kinds.
  - `ServiceMessage` is only for the commands, so it has no `type` and no `create_status()`
    any more. `to_dict()`, `to_bytes()` and `from_bytes()` are gone too: what travels is
    `to_json()`, which takes no arguments any more.

  See [Message transport](https://pyorchestrate.mintlify.app/advanced/utilities/message-transport)
  and [MessageRouter](https://pyorchestrate.mintlify.app/advanced/orchestrator-internals/message-router).

- **Breaking:** every `/api` endpoint of `pyorchestrate-web` answers JSON only.
  The HTML views of agents, status, statistics and history are gone, so opening
  `/api/agents` in a browser shows JSON, and a script that read their HTML has to
  read the JSON instead. The new web console shows the workloads, their replicas
  with process, uptime, CPU and memory, and the event history. It does not show
  the aggregated statistics of the history, nor the threads and the memory share
  of each agent: those are in the API (`/api/history/stats`,
  `/api/orchestrator/stats`) and in the CLI (`history-stats`, `stats`).
  The `Accept` header changes nothing. The functions `create_html_response` and
  `create_json_response` of `PyOrchestrate.web_interface.server`, which were in
  the API reference, are gone too. See
  [Web Interface](https://pyorchestrate.mintlify.app/cli/web-interface#responses).

### Added

- `PostgreSQLPlugin` gives an agent a PostgreSQL connection of its own. It takes a
  connection string from an environment variable, PostgreSQL's connection parameters,
  or nothing, and reads a password from the variable named in `password_env`. It needs
  the new `postgresql` extra.
  See [PostgreSQL](https://pyorchestrate.mintlify.app/learn/agents/plugins/postgresql/postgresql).
- A plugin can be `required`: an agent that cannot initialize it fails the attempt
  before `setup()`. An optional plugin that fails to initialize is still only logged,
  and is now finalized at once rather than when the agent stops. See
  [Communication Plugins](https://pyorchestrate.mintlify.app/learn/agents/plugins/communication-plugins).
- **Breaking:** an agent reads which run it is on in `self.runtime.attempt`: in a Job,
  1 at the first attempt and 2 at the first retry. `runtime` is read-only, so an agent
  that assigns its own `self.runtime` now raises `AttributeError`: rename that
  attribute. See [Jobs](https://pyorchestrate.mintlify.app/learn/orchestrator/jobs).
- `examples/single_file/orchestration/example_job_retry.py` shows `max_attempts`: a Job that succeeds at the
  third attempt. The [Jobs](https://pyorchestrate.mintlify.app/learn/orchestrator/jobs)
  page now states the delays between attempts.
- A `GET` on the address of a gateway Route lists the capabilities you can call there,
  with their descriptions and arguments, so opening it in a browser tells how to use it
  instead of answering `405`. It never runs a capability. A gateway without a token
  shows this to whoever can reach it; with one, the `GET` needs the token too. A `GET` on
  an address without a Route answers `404`, and the `Allow` header of a `405` names both
  methods. See
  [HTTP gateway](https://pyorchestrate.mintlify.app/learn/agents/gateway#see-what-a-route-offers).

- `LoopingAgent.Config.min_interval` puts a limit on how often `cycle()` runs: the minimum
  time, in seconds, between the start of a cycle and the start of the next one. A cycle that
  lasted longer is followed by no wait, and a stop interrupts the wait, unlike a
  `time.sleep()` in `cycle()`. The default, 0, changes nothing. See
  [LoopingAgent](https://pyorchestrate.mintlify.app/learn/agents/built-in-agents/loopingagent#limit-how-often-the-cycle-runs).

- The Manifest page of the web console has an index beside the form, **On this page**: its
  sections, the names in the one you are reading, and which of them the draft edits, adds
  or has refused. Press an entry to go there. The names in a preview lead to the form
  too. On a narrow page one line over the form opens the same list as a menu. See
  [Edit the running configuration](https://pyorchestrate.mintlify.app/cli/web-interface#edit-the-running-configuration).

- The header of the web console chooses the theme of every page: that of the system, as before,
  light or dark. The browser remembers it. See
  [Web Interface](https://pyorchestrate.mintlify.app/cli/web-interface#web-console).

- The web console has a Logs page, at `/logs`: what all the agents write with `self.logger`, as
  it comes, the newest on top, each level in its colour, with the number of lines, errors and warnings, filters by
  workload, agent, level and text, and a button that holds the lines still. It tells where lines are missing. The page of a
  workload leads to it, and so do the name of each replica and an event of the History. In a
  narrow window, as on a phone held upright, each line is one row, and the long ones are read by
  swiping sideways. It reads
  the new `GET /api/logs`, which needs the permission `logs`: with a manifest, `allow:
  development`. **Whoever can open the console can read what the agents write**: on an address
  that other machines can reach, `pyorchestrate-web` now warns when it asks for no token, and
  that others could change things too with `--allow-control`. See
  [Logs](https://pyorchestrate.mintlify.app/cli/web-interface#logs).

- The web console has a Map page, at `/map`: a live drawing of what the orchestrator is made of,
  how it is connected and who calls whom. It shows the Routes, the Services, the workloads and
  the ConfigMaps inside it, the gateway and the command interface on its edge, and outside it
  the HTTP clients, the AI assistant, the CLI and the console itself. A line is green while a
  call goes on, grey when one was made, dotted when the call is only in the code, and red when
  the last one was refused, with the file, the line and the reason a pointer away. On a small
  window it is a list with the same sentences. It needs the permission `connections`. See
  [Map](https://pyorchestrate.mintlify.app/cli/web-interface#map).

- The new command `connections` tells how the parts of an orchestrator are connected: Routes,
  Services, workloads and ConfigMaps, the `call_service` written in the code of each agent, and
  the calls really made by agents, Routes and clients, with those that found no replica.
  Every preset allows it, and `pyorchestrate-web` serves it at `/api/connections`. If `allowed_commands` is a set of your own, add `connections` to it. See
  [Read the connections](https://pyorchestrate.mintlify.app/advanced/orchestrator-internals/command-interface#read-the-connections).

- The orchestrator collects what its agents write with `self.logger`, and the new command
  `logs` reads it, by workload, agent, level and text. An agent that crashed shows the files,
  lines and functions the exception came from, and one that failed without writing, such as a
  killed process, shows why. The lines are kept in memory, the last 1000 of each agent and its
  last 100 errors, from `DEBUG` up, also of the last 20 agents that ended with errors and of the
  last 20 without: see `logs_collect_level` and `logs_lines_per_agent` in
  `Orchestrator.Config`. Agents, console and log files do not change. The command is allowed by
  the `development` preset and when `allowed_commands` is not set: **then every client that
  reaches the command interface can read the logs**. Without the permission nothing is
  collected. See
  [Logging](https://pyorchestrate.mintlify.app/learn/config_and_validation#read-the-logs-from-a-client).

- An agent can have several `call_service` calls in progress at once, one for each
  of its threads, and so keep several replicas of a Service busy. When every replica
  is busy a call waits its turn, within its `timeout`, instead of being refused with
  `429`. The requests of the HTTP gateway still do not wait.
  `Orchestrator.Config.service_max_pending` (default 16) limits the calls of an agent
  in progress or waiting; one more is refused with `429`. When the agent is asked to
  stop, its calls fail at once with `503`, and the replicas finish work whose result is
  lost. No released version has `call_service`; code written against `main`, where a call
  in progress outlived the stop, has to expect the `503`. See
  [Calling a Service from an Agent](https://pyorchestrate.mintlify.app/learn/agents/capabilities#calling-a-service-from-an-agent).

- `pyorchestrate agents` shows how the agent classes in use are made: the methods of the
  template each one writes, its capabilities, methods, settings, attributes and plugins,
  with docstrings and line numbers, and what to correct, such as `cycle()` overridden in
  a `PeriodicAgent` or a `setup()` that does not call `super()`. The class is read, never
  run, and no value written in the code is shown. The new command `agent_classes` is
  allowed by every preset; add it to an `allowed_commands` set of your own. See
  [`agents`](https://pyorchestrate.mintlify.app/cli/runtime-commands#agents).

- The web console has an Agents page, at `/agents`: the agent classes in use with what to
  correct in each, how they are connected to Routes, Services and workloads, and the
  settings of the orchestrator. The page of a class shows the methods PyOrchestrate calls,
  marked required or optional, its own, capabilities, settings and docstrings, and the workloads that use it; the
  page of a workload leads to it. They read the new `GET /api/agent-classes`, which needs the permission
  `agent_classes`. See
  [Agents](https://pyorchestrate.mintlify.app/cli/web-interface#agents).

- `status` also tells the settings of the orchestrator: `run_mode`, `check_interval`,
  `min_ready_time`, `agent_start_timeout`, `agent_stop_timeout`, `history_max_events`,
  `allowed` (the preset, `all` or `custom`) and `gateway`, the address of the HTTP
  gateway. `pyorchestrate status` prints the run mode, the commands and the gateway.

- `JobSpec` and `DeploymentSpec` take the agent class directly:
  `orchestrator.apply(JobSpec("report", Report))`. Its configuration, plugins and
  ConfigMap references go beside it, as `config`, `plugin` and `config_refs`:
  `JobSpec("sales", Report, config=Report.Config(title="Sales"))`. An `AgentTemplate`
  holds them for several workloads, and specs written with it work as before. The same
  holds for the workloads of a `PoolAgent`. `replicas` of a `DeploymentSpec` is 1 when
  it is not given. See
  [Orchestrator](https://pyorchestrate.mintlify.app/learn/orchestrator/index#configure-the-agent).

- `pyorchestrate-web` serves a web console: an Overview at `/` with a timeline of
  the runs, a page for each workload at `/workloads/<name>` with its replicas and,
  with `--allow-control`, Scale and Cancel, and the event history at `/history`,
  where the replicas that start, stop or are replaced together are one line.
  Installing it needs no Node. `examples/single_file/interfaces/web_interface_example.py` now starts an
  orchestrator with some workloads together with the console. See
  [Web Console](https://pyorchestrate.mintlify.app/cli/web-interface#web-console).

- A Job is a definition with runs of its own. `Orchestrator.run_job()`,
  `pyorchestrate run-job NAME`, **Run** and **Run again** on the page of the Job in the
  web console, `POST /api/workloads/{name}/run` and the MCP tool `run_job` start a run,
  the first or a later one. Each run has its own `workload_id`, counts its attempts
  from zero and takes the ConfigMap values published at that moment; the history keeps
  them all. The new command `run_job` is allowed by the `development` preset and by
  `allowed_commands=None`. See
  [Run a Job again](https://pyorchestrate.mintlify.app/learn/orchestrator/jobs#run-a-job-again).

- `JobSpec(..., start="manual")` defines a Job that waits for `run_job` instead of
  starting at once. It does not keep a `STOP_ON_EMPTY` orchestrator open. See
  [Choose when it starts](https://pyorchestrate.mintlify.app/learn/orchestrator/jobs#choose-when-it-starts).

- `apply()` with the name of a Job that is already there edits it: agent,
  configuration, plugins, attempt limit and `start`. It never starts it: the next run
  uses the new definition, and an open run ends as it started. A program that reuses a
  name for new work calls `run_job()` too. See
  [Correct a Job](https://pyorchestrate.mintlify.app/learn/orchestrator/jobs#correct-a-job).

- A YAML manifest can declare Jobs under `jobs`, beside the Deployments or alone:
  `agent`, `config`, `configRefs`, `maxAttempts` and `start`. `pyorchestrate run` runs
  them and stays up, and `pyorchestrate apply` or the Manifest page
  edits them without starting one that is already there. See
  [Declare Jobs](https://pyorchestrate.mintlify.app/cli/configuration#declare-jobs).

- A manifest leaves alone the Jobs it does not name, with `--prune` too, and can take
  over one that a Python program applied by naming it. `apply_manifest` answers with
  the versions of the Jobs the manifest names, to pass as `expected_jobs`: a Job that
  changed after a dry run is refused. `Orchestrator.resources()` has the Jobs, and
  `Orchestrator.generation` counts the definitions of those a manifest manages. See
  [Orchestrators Started from Python](https://pyorchestrate.mintlify.app/cli/configuration#orchestrators-started-from-python).

- The Manifest page of the web console has a form for the Jobs: agent, start, attempts
  and settings, with **Add Job**. **Manage here** takes over a Job that a Python program
  applied, so a wrong setting is corrected in the browser and the Job run again. The
  page of a Job shows its settings, and says when they changed since its last run.
  `get_manifest NAME` and `GET /api/manifest?job=NAME` read the definition of one Job,
  whoever applied it. See
  [Correct a Job](https://pyorchestrate.mintlify.app/cli/web-interface#correct-a-job).

- Workload snapshots have `start`, `runs_started` and `edited_since_run`, `null` for a
  Deployment. `runs_started` is `0` for a Job that never ran, whose `result` is `null`
  as during a run.

- `ps` and `stats` name the `workload` of each agent and the template `revision`
  it runs, `null` outside a workload. In the history, the `data` of an
  `agent_registered` event carries `workload`, `workload_id`, `workload_type`
  and `revision`, and so do the `agent_terminated` event of that instance and the
  `agent_error` published with it when the run failed.

- `history` also returns `instance`, which changes when the orchestrator is
  restarted, and `now`, its clock, comparable with the events' `t_wall`.
  `pyorchestrate-web` has a new `GET /api/console` endpoint that says which
  orchestrator it talks to and whether it can scale, cancel and run. See
  [What Can Be Changed](https://pyorchestrate.mintlify.app/cli/web-interface#what-can-be-changed).

- `pyorchestrate validate` and `pyorchestrate run` check and run a YAML manifest
  declaring ConfigMaps, Deployments, Services and gateway Routes. `--agents`
  names the Python module that defines the agent classes, and the manifest's
  `orchestrator.commands` opens the command interface. The new `manifest`
  extra (`pip install "pyorchestrate-framework[manifest]"`)
  installs PyYAML. See
  [Run from a YAML manifest](https://pyorchestrate.mintlify.app/cli/configuration#run-from-a-yaml-manifest).

- `pyorchestrate apply` applies a changed manifest to the orchestrator that `run`
  started, without a restart: `--dry-run` shows the changes, `--prune` allows
  removals, `--wait` waits for the replicas and `--if-generation` refuses to
  overwrite someone else's change. It sends the new `apply_manifest` command,
  which only the `development` preset and `allowed_commands=None` allow. See
  [Apply Changes](https://pyorchestrate.mintlify.app/cli/configuration#apply-changes).

- `Orchestrator.rollout()` moves the running replicas of a Deployment to its
  current template revision, one at a time. A new replica must stay ready for
  `Config.min_ready_time` (3 seconds) before the next one is replaced, and
  snapshots count such replicas as `available`. A replaced or removed process
  that ignores its stop is terminated after `agent_stop_timeout`. `remove()`, `remove_service()` and
  `remove_config_map()` forget resources, `resize()` changes the worker slots and
  `replace_routes()` the gateway Routes while the engine runs. `apply()` still
  leaves existing replicas on their revision.

- The web console has a page, `/manifest`, that shows the running configuration
  and edits it as a form or as YAML, with a preview before applying. It follows the
  changes made elsewhere, never overwrites a draft and keeps it while you visit the
  other pages. A value that is not accepted stays where it was typed or chosen, with
  the reason, and stops the preview. The page needs the `manifest` extra, and
  `--allow-control` to change anything. See
  [Edit the Running Configuration](https://pyorchestrate.mintlify.app/cli/web-interface#edit-the-running-configuration).

- `pyorchestrate apply` compares the file with what is running instead of the
  previous file, so it also works on orchestrators started from Python. What a
  manifest cannot express, such as plugins, is kept. The new
  `get_manifest` command, in every permission preset, returns the running resources
  as a manifest. An orchestrator started from Python with `allowed_commands=None`,
  the default, now accepts `apply_manifest`: with `--prune` a file can remove its
  Deployments. See
  [Orchestrators Started from Python](https://pyorchestrate.mintlify.app/cli/configuration#orchestrators-started-from-python).

- `Orchestrator.resources()` returns the Deployments, ConfigMaps, Services, Routes
  and worker capacity in force, with the settings each Deployment chose kept apart
  from the class defaults. `Orchestrator.generation` counts their changes, whatever
  made them, and `instance_id` tells an orchestrator from the one before a restart.

- Python ConfigMap operations publish versioned, in-memory configuration for non-sensitive values.

- Deployments accept new template revisions while existing instances and retries keep their pinned inputs. Workload snapshots expose the spec version, current revision and per-revision instance counts.

- PoolAgent can seed local ConfigMaps before applying child workloads. Workload reads expose revision metadata through the CLI, web and MCP adapters.

### Changed

- `examples/` has two folders. `single_file/` holds the one-file scripts, grouped
  by topic (`agents/`, `orchestration/`, `communication/`, `plugins/`,
  `services/`, `interfaces/`); `projects/` holds whole programs. The YAML manifest
  example moved from `yaml_manifest/` to `projects/disk_monitor/`, and
  `cli/py_integration.py`, which used a removed client API, is gone.
- `examples/projects/online_shop/` is a shop that sells one product: customers
  place orders at a checkout, which takes the pieces from a warehouse, the orders
  are refused with `out_of_stock` when the stock is over, and a Job restocks it.
- Removed `example_base_agent.py` and `example_weather_collector.py`, which
  repeated `example_agent_callback.py`. The ZeroMQ examples no longer use port
  5555, where the orchestrator listens for commands: their messages could be
  lost or the script never end.
- `GatewayConfig` and `RouteSpec` are shorter to write: `routes`, `capabilities` and
  `side_effect_capabilities` accept a list as well as a tuple, and so does
  `Orchestrator.replace_routes()`; the name of the Service can be the first argument,
  without `service=`. A single string, such as `capabilities=("summarize")` with its comma
  forgotten, is refused where it is written and not when the gateway starts. Their
  docstrings describe every setting, with an example. See
  [HTTP gateway](https://pyorchestrate.mintlify.app/learn/agents/gateway#configure-routes).

- The runtime monitor now reclaims worker slots and advances the startup queue
  even when the caller never enters `join()`. Thread and process attempts
  report explicit outcomes, and a surviving runtime or unfinished launch
  retains its reservation until it settles.
- **Breaking:** The runtime monitor replaces manual `reap_terminated_agents()`
  calls. For managed attempts, `AGENT_TERMINATED` now follows physical exit
  or a conclusively abandoned launch. A nonrecoverable loop error or failed
  cleanup is recorded as an attempt failure.

- **Breaking:** Ctrl+C makes `Orchestrator.join()` stop the agents and return, as the
  `shutdown` command does. It no longer raises `KeyboardInterrupt`: move what an
  `except KeyboardInterrupt` around it did to after the call. The code of a process agent
  does not get a `KeyboardInterrupt` either: use `on_close()`. A second Ctrl+C terminates
  the process agents that have not stopped yet. A program that waits somewhere else,
  catches `KeyboardInterrupt` and never calls `shutdown()` now waits at its end for its
  process agents, until the next Ctrl+C: it used to end because the signal killed them. See
  [Ctrl+C](https://pyorchestrate.mintlify.app/cli/configuration#interrupting-from-the-terminal).

- A process agent terminated because it ignored its stop takes with it the processes it
  started, such as the agents of a pool, which used to be left running. Those in a process
  group of their own are left alone.

- The CLI, the web interface and the MCP server send their commands through a
  single function, `PyOrchestrate.client.request`, instead of two copies of
  the same code in `cli.CommandClient` and `web_interface.server.OrchestratorClient`.
  Both classes keep their signatures, return values and exceptions. It raises
  `OrchestratorUnavailable`, whose `timed_out` tells a missing response from a
  channel that could not be opened, and rejects a timeout that is not
  positive, which zmq would have turned into a wait with no end.
- CI type-checks the package: `mypy` is a required job next to `black` and
  `flake8`, configured in `[tool.mypy]` and pinned to `2.3.1` in the `dev`
  group, so `uv run mypy` locally is the same check CI runs. It reads the
  standard library of `3.11`, the floor in `requires-python`, for the same
  reason `[tool.black]` pins `target-version`. This is the gate the previous
  release's `py.typed` marker asks for: the annotations are shipped, so a wrong
  one is a user's error, and nothing was watching them. `check_untyped_defs`
  is on, so the gate also reads the bodies of the functions that carry no
  annotations yet; the findings it added are fixed: `PoolAgent._orchestrator`
  is declared `Orchestrator | None` instead of being inferred as `None`, and the
  key set in `PluginManager` says it holds `str`.
- The remaining thirteen type errors in the package are gone, so `mypy` is
  clean: `payload`, `params`, `agent_stat` and `info` say they hold JSON rather
  than being inferred from their first key; `AgentEntry._instance` and
  `ConfigValidationWarning.errors` state what they hold; and
  `EventStore.get_capacity_info()` no longer claims a third level of nesting
  that its `summary` key never had. None of these changes what the code does at
  runtime.
- The `production` and `read_only` permission presets also allow the new
  `capabilities` and `invoke` commands — calls to capabilities without side
  effects only — and `monitoring` allows `capabilities`. `development` and
  `allowed_commands=None` allow everything, `invoke-control` included. An
  explicit set of commands allows nothing new. The warning logged for a command
  interface reachable from other hosts now names `invoke` as well.

- The access log of `pyorchestrate-web` leaves out the `GET` requests under
  `/api` that succeed: one open console made some 130 000 lines a day. Errors,
  changes and pages are still logged.

### Security

- Any web page open in the browser of someone using `pyorchestrate-web` with
  `--allow-control` and without a token could cancel a Job. A `POST` with an
  `Origin` header must now have `Content-Type: application/json`, and is refused
  with `415` otherwise; a browser cannot send that type to another site without
  permission. A page of an allowed origin that cancels has to send the header
  too. Programs without an `Origin`, such as `curl`, are not affected. Released
  versions have no cancel, so this concerns only those in between. See
  [Authentication](https://pyorchestrate.mintlify.app/cli/web-interface#authentication).

### Fixed

- Ctrl+C killed the process agents in the middle of their work, each with a
  `Lifecycle failed` line and a traceback, and `on_stop()` did not run. With thread
  agents, the program never ended. The signal now reaches only the main program, which
  stops the agents, as `pyorchestrate run` already did.

- The values of `LoggerFactory.set_defaults()` did not reach an agent that runs in a
  process of its own, where processes start with `spawn` (macOS, Windows): its log
  file went to the default directory, with the built-in rotation, retention and
  compression. The agent now takes the values in force when it starts, and so do the
  agents of a `PoolAgent`. See
  [Logging](https://pyorchestrate.mintlify.app/learn/config_and_validation#logging).

- `LoggerConfig(level="TRACE")` and `LoggerConfig(level="SUCCESS")` were both taken as
  `DEBUG`: the first lost the `TRACE` messages, the second also wrote `DEBUG` and
  `INFO`.

- The HTML monitoring pages of `pyorchestrate-web` let the content of agents and
  events, and query parameters, inject HTML and script, in 0.3.0 too. Those pages
  are gone: the API answers JSON, and the web console shows the values as text,
  under a Content Security Policy that allows no inline script.

- `pyorchestrate-web` answered `404` on `/api/workloads/{name}`, `scale` and
  `cancel` included, when the name of the workload has a slash. Percent-encode the
  slash as `%2F`.

- An error while stopping a replica, such as the system running out of threads,
  ended the thread that manages the workloads, and every later call on the
  orchestrator hung. The agent is now stopped anyway, and a step that fails is
  tried again without holding up the other workloads.
- `Orchestrator.apply()` could accept a workload with the values of a ConfigMap
  that was removed and created again while the workload was being checked, because
  the new map has the same version number. The contents are now compared.
- Plugins declared on a parent `Plugin` class were not initialized for a
  standalone agent or an orchestrator, only for agents run by a workload. Plugins
  now also start in the order they are defined, which used to change at every run.
  See [Plugin Manager](https://pyorchestrate.mintlify.app/advanced/utilities/plugin-manager).
- Process agents never started while the main thread was reading standard input
  with `sys.stdin.read()`, a loop over `sys.stdin`, or `input()` on anything but a
  terminal. It happened where `multiprocessing` forks, the default on Linux up to
  Python 3.13: the agent waited for a lock held by the reading thread. See
  [Thread or process](https://pyorchestrate.mintlify.app/learn/agents/types#thread-or-process).
- Where `multiprocessing` forks, a process agent could hang while starting if
  other agents started at the same moment, thread agents above all: it inherited
  the lock of the logger, or that of stdout or stderr, while another thread held
  it. Threads of your own can still cause this. See
  [Programs with their own threads](https://pyorchestrate.mintlify.app/learn/agents/types#programs-with-their-own-threads).
- The Manifest page of the web console could apply a draft to an orchestrator that
  was started again after the preview, and overwrite a configuration nobody had
  seen: the generation, the only thing compared, starts over with it. The page now
  sends the instance too, and asks for a new preview. `apply_manifest`,
  `ManifestRuntime.apply()` and the `preview` and `apply` endpoints take it as the
  optional `expected_instance`. See
  [`apply`](https://pyorchestrate.mintlify.app/cli/runtime-commands#apply).
- The Manifest page of the web console said that the HTTP gateway was off, and
  offered no **Add Route**, when the gateway was running without a Route that a
  manifest can list. `get_manifest` and `ManifestRuntime.describe()` now return
  `gateway`, with the `port` it was given, or `null` when it is off. See
  [`apply`](https://pyorchestrate.mintlify.app/cli/runtime-commands#apply).
- In Safari, the icon of the web console stayed black in a dark browser. It is now white
  there, and follows the system while the page is open.
- In Safari, the web console drew the ring of the keyboard focus around the title of
  every page opened with a click. It is now there only for who opens it with the keys.
- The title of the Manifest page of the web console lost the keyboard focus once the
  configuration was read, the first time the page was opened.
- Previewing or applying a manifest validated the configuration of each Deployment
  twice, so a slow `Config` validator held up the answer for twice as long.
- `stats` gave the orchestrator's own uptime to a process agent not started yet.
- The MCP server marked `cancel_job` as not destructive, although a cancelled Job
  cannot be resumed.

- `finalize()` on a ZeroMQ plugin blocked forever when a message was still
  queued for a peer that had gone away, so the agent could not stop. Queued
  messages now get one second to leave and are then dropped. If a slow peer
  needs longer, set `zmq.LINGER` with `setsockopt()`. See
  [Messages still queued at shutdown](https://pyorchestrate.mintlify.app/learn/agents/plugins/communication-plugins#messages-still-queued-at-shutdown).
- Stopping or scaling down a process agent that had just been killed (`SIGKILL`,
  out of memory, a signal to the whole process group) could block the
  orchestrator for good, `shutdown()` included. Process agents now receive
  their events as
  [`ProcessEvent`](https://pyorchestrate.mintlify.app/api/utilities), which has
  the methods of `multiprocessing.Event` but never waits for a dead process.
- A process agent that died while it was writing to the orchestrator (`os._exit`,
  `SIGKILL`, out of memory, a forced termination) could block everything else for
  good: the process agents started later never became ready nor exited, capability
  calls to the running ones timed out, and `shutdown()` hung. All the agents wrote to
  one queue, and the dead one left its lock taken or half a message in it. Each
  agent now has a line of its own, and a message cut short is dropped.
  What a process wrote before it exited is handled before its termination is
  published. The process of an agent whose orchestrator had been killed never ended if
  it had more to send than the queue had room for: now it does. See
  [The line of an agent](https://pyorchestrate.mintlify.app/advanced/utilities/message-transport#the-line-of-an-agent).
- `cli.CommandClient.send_command()` never closed its ZeroMQ channel, so every
  command left a context and a socket open for the life of the process. It
  now closes it before returning.
- Unexpected nonzero process exits now emit `AGENT_ERROR` with the exit code.
  The worker pool reports termination even when the agent exits without
  sending a close message, with one `AGENT_TERMINATED` event per generation.

- An explicit stop now lets `join()` reach bounded shutdown in
  `STOP_ON_EMPTY` mode even when an agent ignores the stop request.
- Repeated `shutdown()` calls report agents that are still alive.
  Quarantined threads can finish after the agent message channel closes.

- `pyorchestrate create` protects an existing `starter.py`. A newly generated
  starter runs in daemon mode so CLI commands work even before agents are registered.

- Web monitoring requests no longer block the HTTP event loop while waiting
  for ZeroMQ replies. Health checks remain responsive during a slow or
  unreachable orchestrator; the five-second timeout and response payloads
  are unchanged. Each request also closes its ZeroMQ channel in the worker
  that created it, avoiding socket cleanup from a different thread.

- Documentation snippets that misled or failed a type checker: the validation
  example declared its agent's `Config` on `BaseClassConfig` instead of
  `BaseProcessAgent.Config`, which mypy rejects as an incompatible override of
  `config`; the multiple-agents example passed `debug=True`, which is not a
  setting and which nothing reads; the Weather Collector example bound its
  config with a bare `Config = WCConfig`, which a type checker reads as a
  variable and refuses as the type of `config`, so it is now a `TypeAlias`;
  and two snippets used names they never imported. The two scripts under
  `examples/` that carried the first two mistakes are fixed too.
- `stats` reported the orchestrator's own cpu, memory and thread count as an
  agent's whenever that agent had an instance but no started process. The pid
  read from such an instance is `None`, and `psutil.Process(None)` is the
  *current* process, so the numbers were the orchestrator's — printed next to
  `"pid": None`, which is the tell. The measurement is now taken only for a pid
  that exists, and the agent shows `N/A` like a thread agent does. Found by the
  type checker this release adds to CI.
- No agent class satisfied `AgentProtocol`, so `AgentEntry(MyAgent, ...)` —
  the way a `PoolAgent`'s `agents_entry` is written — failed type checking in
  a user's project, built-in agents included. The protocol declared `config`
  and `plugin` as settable attributes, which a type checker treats as
  invariant, while every agent narrows them to its own inner `Config` and
  `Plugin`; and it declared `ident` and `pid` settable, while
  `threading.Thread` and `multiprocessing.Process` expose them as read-only
  properties. The four are now read-only protocol members, and
  `test/typing_agent_shape.py`, type-checked by `mypy` in CI, holds the
  documented agent shapes to it. Code that assigns one of the four through a
  reference typed as `AgentProtocol` no longer type-checks; nothing changes at
  runtime.
- `super().runner()` and `super().cycle()` — the first line of every
  documented `PeriodicAgent` and `LoopingAgent` hook — were a `safe-super`
  error under mypy as soon as the override carried an annotation: both
  abstract hooks had a trivial body, which a type checker refuses to call
  through `super()`. They now end in an explicit `return None`; they are still
  abstract and still do nothing, so nothing changes at runtime.
- A `PeriodicAgent` whose `setup()` override forgot `super().setup()` died with
  `AttributeError: ... has no attribute '_timer'` on its first cycle. The
  `timer` property has a guard that says "Did you forget to call setup()?",
  but `_timer` was only ever assigned by `setup()` itself, so the guard could
  not run. `__init__` now declares it, and the error names the missing call.
- The command endpoint read a request's payload without checking its shape,
  so a client sending a string, a `null` or a list as the payload, a
  `command` that is not a string or `args` that is not a list got back a
  Python internal — `'str' object has no attribute 'get'`,
  `unhashable type: 'list'` — and a `CLI_ERROR` event recorded with it. Those
  requests are now rejected with code 400 and a message naming the field.
- The `BaseClass.Config` docstring example set `logger`, which is not a
  setting: it landed among the user-defined attributes and the logger level
  stayed `DEBUG`. It now sets `logger_config`. `LoggerConfig.level` is
  documented as the level name it is, not as an `int`.

### Added

- `pyorchestrate-mcp`, an MCP server that exposes a running orchestrator to
  AI applications speaking the Model Context Protocol (Claude Desktop, Claude
  Code, Codex). It is installed by the new `mcp` extra
  (`pip install "pyorchestrate-framework[mcp]"`),
  runs on the `stdio` transport, and
  forwards every tool call to the command interface, like the web interface.
  The tools `list_agents`, `agent_status`, `dependencies`, `stats`, `history`
  and `history_stats` are always listed; `start_agent` and `stop_agent` only
  with `--allow-control`; `shutdown` never. The orchestrator's
  `allowed_commands` still decide what is permitted: a denied command comes
  back to the model as a tool error with code 403.
- Agent capabilities: an agent method decorated with `@capability`
  (`PyOrchestrate.core.capabilities`) can be called through a Service
  while the agent runs. Its parameters and return type are annotated with
  JSON-compatible types, from which a JSON Schema is generated; a declaration
  that breaks the rules makes `register_agent` raise `TypeError`. The method
  runs in a dedicated thread of the agent, concurrently with
  `execute`/`cycle`/`runner`, one call at a time per agent, from the end of
  `setup()` until `execute()` returns. Each call has a deadline: one that no
  replica took by then is never run, and one that has started is never
  interrupted. Stopping an agent waits for the call in progress. See the new
  [Capabilities](https://pyorchestrate.mintlify.app/learn/agents/capabilities)
  page and `examples/single_file/services/example_capabilities.py`, a garden with a `sensors` and a
  `valve` agent that an AI client combines.
- The runtime commands `capabilities [service]`, which lists the Services with
  their capabilities and the state of their replicas, and names the workloads whose
  capabilities nobody can call for want of a Service, and `invoke`, which calls a
  capability of a Service. As with `call_service`, the orchestrator picks a replica
  that is free, and the call waits when none is; a client can also name the exact
  replica, to find out why it misbehaves. The answer is the result or a code: 400,
  403, 404, 409, 429, 500, 502, 503 or 504. No thread waits for a call, so a slow
  Service holds up neither the other commands nor the calls to other Services:
  `Orchestrator.Config.service_max_pending` limits the calls of each kind of client
  to each Service. Every `invoke` is recorded in the history as
  `CAPABILITY_INVOKED`, with the Service, the replica and the client. The new
  `invoke-control` permission in `allowed_commands` lets `invoke` call the
  capabilities declared with `side_effects=True`. The CLI has
  `pyorchestrate capabilities [SERVICE]` and `pyorchestrate invoke SERVICE
  CAPABILITY [--args JSON] [--replica NAME] [--timeout S]`. No released version has
  `invoke`; code written against `main` that names an agent has to declare a
  Service and name that, and the settings `capability_max_pending` and
  `command_invoke_workers` are gone.
- `pyorchestrate-mcp` has one tool for each capability of a Service, named
  `<service>__<capability>` and answered by any free replica, read from the
  orchestrator each time the client lists the tools, plus a `list_capabilities`
  tool. `--service NAME`, which can be repeated, shows only those Services.
  Capabilities with side effects are listed only with `--allow-control`, and marked
  destructive.
- The [PEP 561](https://peps.python.org/pep-0561/) marker
  (`PyOrchestrate/py.typed`), so a type checker in a consumer's project reads
  the annotations instead of treating an installed PyOrchestrate as untyped.
  Outside a source checkout `self.config` was `Any`, which is the opposite of
  what re-declaring `config: Config` is documented to give you.

### Changed

- **Breaking:** `ZeroMQPubSub.send()` takes `blocking` as its second parameter,
  like every other plugin, and `topic` as a keyword-only one; it returns
  `None`. Its signature was `send(message, topic=b"", blocking=True)`, which
  meant that code written against the base class it inherits from --
  `ZeroMQSocketPlugin.send(message, blocking)`, the signature the
  documentation describes as shared -- passed its blocking flag as the topic:
  `send(message, False)` raised `TypeError: Frame 0 (False) does not support
  the buffer interface` from pyzmq. Passing the topic positionally still works
  and raises a `DeprecationWarning`, so `send(message, b"topic")` keeps
  publishing on `b"topic"` rather than silently sending on the empty topic;
  the three-argument form `send(message, topic, blocking)` raises `TypeError`.
  The declared return type never had a value behind it: `send_multipart()`
  returns a `MessageTracker` only with `track=True` and `copy=False`, neither
  of which this method passes, so it always returned `None`.
- `Config` and `Plugin` on `BaseClass`, `BaseAgent`, `LoopingAgent`,
  `PeriodicAgent`, `PoolAgent` and `Orchestrator` are annotated as
  `TypeAlias`. mypy reads a bare `Config = AgentConfig` as a variable and
  rejects a variable as a base class, so the documented
  `class Config(PeriodicProcessAgent.Config)` raised two errors in the *user's
  own file* as soon as the annotations became visible — the marker above would
  have made the framework's central pattern unusable under mypy. The
  assignments are untouched, so nothing changes at runtime; on the package
  itself the annotation takes mypy from 41 findings in 13 files to 14 in 7.
- Pygments is pinned (`2.21.0`) in the `dev` group and in the API reference
  workflow, next to Sphinx. It writes the HTML of every code sample in
  `docs/sdk-artifacts/`, and its escaping changes between releases: left
  floating in CI while `uv.lock` held `2.20.0`, a local regeneration rewrote
  files whose docstrings had not changed, and each new Pygments release would
  have produced a regeneration commit of its own.

### Removed

- **Breaking:** `OMemory.get_agent_stats()` and `get_agent_instance()`,
  `AgentLifecycleManager.join_agent()`, `is_attempt_alive()` and `get_all_agents()`,
  `LifecycleStartResult.live_failure` and the `record_event_callback` argument of
  `AgentEntry`. Nothing used them since workloads replaced per-agent commands.
  Read `Orchestrator.workload()`, or the event history for what happened to an agent.
- `PyOrchestrate/templates/starter.py`. The `create` command writes
  `CLIConstants.STARTER_TEMPLATE`, a string literal in `cli.py`, and nothing in
  the package, the tests or the documentation ever read the template file. It was
  not shipped either: `PyOrchestrate/templates/` has no `__init__.py`, so
  `packages.find` skipped it and the built wheel never contained it. The two
  copies had drifted apart in the meantime — the file still registered a bare
  `BaseAgent` subclass and predated the loopback default of the command
  interface — so the only way to use it was to copy it off GitHub and get
  `AttributeError: 'MyAgent' object has no attribute 'is_alive'`.
- `test/test_messaging_client.py`. Its single test case was decorated
  `@unittest.skip("Unix socket tests deprecated - ZMQ tests in
  test_communication_plugin.py")` and covered an API that no longer exists:
  `MessageChannel("unix_socket", path)`, `_connect_to_server()` and
  `_send_to_unix_socket_client()` are all gone from `messaging.py`, so the four
  tests could not have run even with the skip removed.

### Fixed

- Registering an agent class with no process or thread flavour is refused by
  `register_agent` with a `TypeError` naming the flavours to derive from. A
  direct subclass of `BaseAgent` registered and started happily, then brought
  the whole `join()` loop down on the first reap pass with
  `AttributeError: 'MyAgent' object has no attribute 'is_alive'`, after a
  `CRITICAL ... worker slot is quarantined` that pointed at the wrong thing:
  `start()`, `join()` and `is_alive()` come from `multiprocessing.Process` and
  `threading.Thread`, not from `BaseAgent`. The Getting Started page invited the
  mistake -- "All user-defined agent must inherit first from the `BaseAgent`
  class" -- and now names the flavours; its hierarchy diagram no longer shows
  `OneShotAgent`, `RecoveryAgent`, `TriggeredAgent`, `ConditionalAgent`,
  `DeferredAgent` and `EventDrivenAgent`, none of which exist in the package.
  The "Agent Types" section of the introduction had the same problem from the
  other side, offering `OneShotAgent`, `EventAgent` and `ScheduledAgent` as
  three of the five types to choose from; it lists the four that exist, in their
  process and thread flavours. Its illustration is no longer shown, because it
  spells out those same five names in the picture -- the two `types_*.svg` files
  are kept for whoever redraws them.
- The API Reference workflow did not rebuild on a version bump. Sphinx reads
  `release` from the installed package metadata, so the version does reach the
  artifact — `globalcontext.json` carried `release: "0.2.0"` and `cli.fjson`
  rendered it as a default argument — but `pyproject.toml`, the one file that
  version comes from, was not among the paths that trigger the workflow. A
  release therefore left the published API reference showing the previous
  version until some unrelated docstring change happened to rebuild it. It is
  in the trigger paths now.

## [0.3.0] - 2026-09-03

### Removed

- **Breaking:** `PyOrchestrate.settings` has been removed. `LOG_FOLDER` and
  `LOG_LEVEL` were read by nothing, and `LOG_FOLDER` pointed inside the
  installed package (`site-packages/PyOrchestrate/logs`), which is not a
  writable location. Configure logging through `LoggerFactory.set_defaults()`
  or the agent's `logger_config` instead.
- `PyOrchestrate/web_interface/static.js`, referenced by nothing and not
  shipped in the wheel.
- **Breaking:** `PyOrchestrate/core/utilities/scheduler.py` and its `Scheduler`
  class. Nothing in the package, the tests or the examples imported it, yet it
  was listed in `sphinx/utilities.rst` and therefore published in the API
  reference as if it were supported. Use `PeriodicAgent` for scheduled work, or
  `PyOrchestrate.utilities.periodic_timer.PeriodicTimer` for a bare timer.
- The `if __name__ == "__main__"` demo block in
  `PyOrchestrate/utilities/logguru.py`. Examples belong in `examples/`.
- `requirements-dev.txt` and `requirements-web.txt`, replaced by the `dev`
  dependency group and the `web` extra in `pyproject.toml`.
- `.devcontainer/`, which declared only `tasks` — no `image`, `build` or
  `dockerComposeFile` — and therefore never defined a usable environment. Use
  `uv sync --extra web && uv run pytest`.
- The Copilot guidance under `.github/` (`copilot-instructions.md`,
  `instructions/`, `context/`, `chatmodes/`). Nothing kept those 3,672 lines in
  sync with the code: they ended up offering copy-paste snippets importing
  `HeartbeatPlugin`, which does not exist, and importing
  `AgentTerminationStatus`, `OrchestratorEvent` and `RunMode` from
  `PyOrchestrate.core.utilities`, which exports none of them. `CLAUDE.md` and
  `.claude/skills/` are now the single place where the conventions live.

### Added

- `PyOrchestrate.core.utilities.messaging.is_local_only()`, which tells whether a
  socket bound to a ZeroMQ endpoint can be reached from another host. `tcp://`
  on loopback, `ipc://` and `inproc://` cannot; a wildcard, a routable address
  and a host name that cannot be resolved to loopback can. `CommandInterface`
  uses it to decide whether binding deserves a warning.

- `Orchestrator.shutdown()`, the complete teardown `join()` performs when its
  loop exits, callable on its own for an orchestrator nothing drives with
  `join()`. It stops and joins the agents, records the `SHUTDOWN` event, stops
  the channel handlers, finalizes the plugins and releases the event bus and the
  message channel, returning the names of any agents still alive. Calling it
  twice is a no-op.
- `Orchestrator.reap_terminated_agents()`, one pass of the bookkeeping the
  `join()` loop does per tick: an agent that has finished gives its worker slot
  back, which is what starts the next queued agent. Needed by any driver other
  than `join()`.
- `OrchestratorConfig` and `OrchestratorPlugin` are exported from
  `PyOrchestrate.core.orchestrator`. The package advertised twenty names,
  including internals such as `WorkerStartStatus`, but not the two classes
  needed to configure an orchestrator: they had to be imported from
  `PyOrchestrate.core.orchestrator.orchestrator`, which is what the
  documented examples were doing.
- `ZeroMQSocketPlugin`, the base the five socket plugins now derive from,
  exported from `PyOrchestrate.core.plugins`. It carries the `socket` property,
  `send()`, `recv()`, `setsockopt()` and `finalize()`; `initialize()` is its
  only abstract method. Subclass it to wrap a ZeroMQ socket type this module
  does not cover; the "Communication Plugins" page walks through one.
- `setsockopt()` on every socket plugin. It existed only on `ZeroMQPubSub`,
  although the underlying socket is the same on all of them.
- `PluginProtocol` is exported from `PyOrchestrate.core.plugins`, next to the
  plugins that implement it, instead of only from
  `PyOrchestrate.core.plugins.plugin_protocols`.

### Changed

- **Breaking:** `OrchestratorConfig.command_zmq_address` defaults to
  `"tcp://127.0.0.1:5555"` instead of `"tcp://*:5555"`. The command interface is
  enabled by default and authenticates nobody, so the old default put an
  unauthenticated control port on every network interface of every orchestrator:
  whoever reached port 5555 could `shutdown` it, `start` and `stop` its agents,
  and read the agent configurations `ps` serializes — user-defined `Config`
  fields included. Loopback is what the rest of the framework already assumed:
  the CLI connects to `tcp://127.0.0.1:5555`, `WebServerConfig.host` is
  `127.0.0.1`, and the documentation told readers to override the default in
  four different places. Deployments that need remote CLI or web clients must
  now set `command_zmq_address="tcp://*:5555"` explicitly, and should pair it
  with a restrictive `allowed_commands`.

- `CommandInterface` logs a warning when the address it binds is reachable from
  other hosts, naming the address and what an unauthenticated client can do with
  it. Deliberately a log line and not a `ValidationResult`: with the default
  `ValidationPolicy(ignore_warnings=True)` a WARNING result makes
  `BaseClassConfig._validate` raise `ConfigValidationWarning`, which would break
  every intentional wildcard bind rather than inform it.

- The `pyorchestrate create` scaffold (`CLIConstants.STARTER_TEMPLATE`) and
  `examples/cli/example_cli_interface.py` bind `tcp://127.0.0.1:5555`. The
  scaffold used to write out `tcp://*:5555` explicitly, so the first file a new
  user ran opened the port to the network.

- The README is a tour of the framework that links to the documentation site
  instead of a second copy of it: 424 lines down to 245. The `create`
  troubleshooting list, the "Modern Architecture" section that restated the
  `Config` and `Plugin` sections a second time, and the documentation build
  commands duplicated from `CONTRIBUTING.md` are gone. Both remaining snippets
  were executed before being committed. Links that pointed at `.mdx` files in
  the repository, which GitHub serves as plain text, now point at the rendered
  pages on https://pyorchestrate.mintlify.app.
- The README documents the runtime CLI commands (`ps`, `status`,
  `dependencies`, `start`, `stop`, `history`, `history-stats`, `stats`,
  `commands`, `shutdown`) and `pyorchestrate-web`. It described `create` alone,
  which is the only one of the eleven that does not talk to a running
  orchestrator.
- The documentation site links to GitHub once, from the navbar. The same link
  was also declared as a global anchor in `docs.json`, so it appeared a second
  time at the top of the sidebar on every page. The footer social link is
  unchanged.
- The Weather Collector example callouts now show their headings and render the
  `requests` installation command as a separate code block.
- **Breaking:** `MessageRouter` takes an `OrchestratorEventBus` as its first
  argument instead of an `EventManager`, and exposes it as `router.event_bus`
  rather than `router.event_manager`. Framework integrations that build a
  router by hand must pass `orchestrator.event_bus`; passing the bare event
  manager still dispatches callbacks but records nothing in history.
- **Breaking:** `fastapi`, `uvicorn` and `pydantic` are no longer core
  dependencies. They are only used by the web interface and now live in the
  `web` extra: install with `pip install "PyOrchestrate[web]"` to keep
  `pyorchestrate-web` working.
- **Breaking:** `requests` is no longer a dependency. The package never
  imported it; only the examples do. Install it yourself to run those.
- **Breaking:** `EventManager` keys its listeners by the enum member instead of
  by `event.name`. `AgentEvent` and `OrchestratorEvent` overlap on
  `AGENT_READY`, `AGENT_TERMINATED`, `AGENT_ERROR` and `AGENT_HEARTBEAT`, and
  those members used to share a single listener list: a callback registered for
  `AgentEvent.AGENT_ERROR` was invoked when the orchestrator emitted
  `OrchestratorEvent.AGENT_ERROR`. Code that relied on that collision must now
  register the member the source actually emits.
- The version number has a single source of truth. It is declared only in
  `pyproject.toml` and exposed as `PyOrchestrate.__version__`, read from the
  distribution metadata. `CLIConstants.VERSION` and the FastAPI `version` now
  derive from it instead of repeating the literal.
- Dependencies upgraded to close the advisories reported against the
  repository, including `starlette` 1.3.1 (via `fastapi` 0.140.0) and
  `urllib3` 2.7.0.
- Docstrings, comments and error messages translated to English across
  `logguru.py`, `memory.py` and the Sphinx configuration.
- `ZeroMQPubSub`, `ZeroMQReqRep`, `ZeroMQPushPull`, `ZeroMQRouterDealer` and
  `ZeroMQPair` derive from `ZeroMQSocketPlugin` and implement only
  `initialize()` plus what is genuinely theirs — PubSub's topic frame,
  PushPull's direction guards, RouterDealer's multipart pair, Pair's `bind`.
  339 of `com.py`'s 912 lines sat in methods with a byte-identical twin
  elsewhere in the same file: `finalize()` in five copies, the `socket`
  property in five, `send()` and `recv()` in three each. No behaviour change,
  and the constructors keep their signatures.
- `PluginProtocol.set_owner` is no longer abstract. Its body was already `pass`,
  so every plugin that ignores the owner had to write
  `return super().set_owner(owner)` to become instantiable — six copies in
  `com.py` alone. Plugins that override it are unaffected.
- `ZeroMQPubSub` raises the same "Socket not initialized. Did you forget to
  call initialize?" message as the other four when the socket is used before
  `initialize()`. Its copy of the guard said "call initialize method?".
- The `com` module's API reference entry is generated with
  `:inherited-members:`. Without it, autodoc would list each plugin with only
  its constructor and `initialize()`, dropping the `send()`/`recv()`/
  `finalize()` users actually call now that they live on the base.
- CI's blocking `flake8` run also selects `F401`, `F811` and `F841`. The
  previous `E9,F63,F7,F82` let dead code through: fourteen unused imports
  across six modules, `heartbeat.py` importing `Optional` twice in one
  statement and `core.utilities.event` twice in two, and a discarded local in
  the web interface all passed a green build.
- `PyOrchestrate.core.plugins` declares an `__all__` and imports
  `PyOrchestrate.core.plugins.heartbeat` once instead of in two consecutive
  statements, matching the other packages' layout.

### Removed (internal)

- Dead code that the narrower `flake8` select never reported: the unused
  imports above, the `if unknown_commands:` block in
  `CommandPermissions.validate_commands` whose whole body was `pass`, six
  f-strings with no placeholders, and four `except Exception as e` clauses in
  the tests that never read `e`. No behaviour change.
- The web interface's `create_pretty_json_response` is now
  `create_json_response`. It built a `pretty_json` string, discarded it and
  returned the compact `JSONResponse` its name denied — the responses are
  unchanged, the name now matches them. The helper is internal to
  `web_interface/server.py`.

### Fixed

- The three ways a runtime command can report why it failed all threw the
  reason away, each in its own place. `pyorchestrate stats` printed
  `Error: Unknown error` for every failure: it read the reason from `message`,
  while `ServiceMessage.create_command_response()` carries it under `error`, so
  a `stats` left out of `allowed_commands` never told the user which commands
  were allowed. `status AGENT_NAME` answered `500 Failed to get status for X:
  Agent X not found` for an unregistered agent, because the `404` it raises is
  caught by its own `except Exception`; `start` and `stop` re-raise
  `CommandException` and report `404` as they should. And the web interface
  answered `500 Communication error: 503: Cannot connect to orchestrator at
  ...` when the orchestrator was not running, its `503` being raised inside the
  `try` that turns anything into a `500`: an orchestrator that is simply down
  looked like a fault of the web server. The reason now survives all three
  paths, and `OutputFormatter.format_error()` is the single place the CLI
  renders it.
- The API Reference workflow could not publish anything. It committed the
  regenerated Sphinx artifact straight to `main`, which no longer accepts a
  direct push: every attempt ended in
  `GH013: Repository rule violations found for refs/heads/main`. The breakage
  was silent for weeks because a run with nothing to commit never reaches the
  push and passes, so it only surfaced once a change finally left the artifact
  stale — meaning the published API reference had been frozen at the last
  successful run. The artifact now arrives as a pull request, which is what the
  rule asks for, on a branch the job owns and force-pushes so an open pull
  request is updated in place instead of one piling up per docstring change.
- The pull request that workflow opens was unmergeable. GitHub does not start
  workflow runs for events raised with `GITHUB_TOKEN`, and `pull_request` is
  one of them, so the test run was filed as `action_required` and never
  executed; with the checks required on `main`, the generated pull request
  stayed blocked forever and the published API reference stayed stale anyway —
  the previous fix moved the breakage one step down rather than removing it.
  The job now dispatches the test workflow against its own branch as its last
  action. `workflow_dispatch` is the one event GitHub exempts from that rule,
  and the run reports against the branch head — the pull request head — under
  the same `build (3.x)` job names, which is what the required checks match on.
  `PyOrchestrate Test` gained the `workflow_dispatch` trigger this needs.
- A ZeroMQ plugin terminated a context it did not own. `finalize()` called
  `zmq.Context.term()` unconditionally, but `term()` blocks until every socket
  in the context is closed: an agent whose `Plugin` class declared two socket
  plugins over one shared context — the single context per process the
  plugins' own warning asks for — hung forever in the first `finalize()`, on
  the socket its sibling still held. `PluginManager.finalize_plugins()` runs
  from the `finally` of `BaseAgent.run()`, so the agent never reached
  `close_event`: a process agent had to be force-terminated at shutdown, a
  thread agent could not be terminated at all. Terminating the context also
  poisoned it for the siblings still using it, which failed with
  `ZMQError: Context was terminated`. `finalize()` now closes its socket and
  terminates only a context the plugin itself created; one received from the
  caller belongs to the caller.
- **Breaking:** `ZeroMQPoller` allocated a `zmq.Context` nothing ever used.
  `initialize()` only builds a `zmq.Poller`, which takes no context, and
  `finalize()` never terminated the one the constructor had created, so every
  poller built without an explicit `context` left a live context — and the
  file descriptor it opens — behind for as long as the poller was referenced:
  for a poller declared in a `Plugin` class, the lifetime of the process. The
  constructor now stores the context it is given and creates none, which is
  the breaking part: `poller.context` is `None` when the argument is omitted,
  where it used to be a fresh context. The argument itself stays, so a poller
  can still be declared next to the socket plugins from the one context they
  share, and the ownership rule holds for it as it does for them — a context
  passed to the poller is never terminated by it and remains the caller's.
- The README's ZeroMQ example never delivered a message. It bound the publisher
  to `tcp://*:5555`, which is the orchestrator's own default
  `command_zmq_address`, so the socket collided with `CommandInterface` and the
  subscriber received nothing — for 50 seconds of runtime, 2 messages published
  and 0 received. Both `except:` clauses in the snippet were bare, so the
  `zmq.Again` this raised on every cycle was reported as "No weather data
  available" and read as normal operation. The README now shows the pattern
  from `examples/communication/example_zmq_pubsub.py`, which runs to
  completion, and states explicitly that port 5555 is reserved.
- Asking the event store for the history of an agent that had never sent a
  heartbeat allocated a bucket for it, permanently. `BucketRingStore.last()`
  indexed its `defaultdict`, and the agent name arrives straight from the
  request — `pyorchestrate history --agent NAME --type agent_heartbeat`, or the
  same query over HTTP — so the one component whose premise is constant memory
  had an unbounded growth path reachable from the command interface, and
  `capacity_info()` counted the phantom agents in `agents_known`. Only
  `append()` creates a bucket now.
- `Config.to_dict()` reported only the settings defined on the leaf class. It
  read `self.__class__.__dict__` instead of the MRO, so every inherited default
  was missing, and it skipped underscore keys, so the user-defined values in
  `_custom_attr` were missing too — a `PeriodicAgent` config subclass reported
  `execution_interval` and nothing else. This is what `pyorchestrate ps` and
  `GET /api/agents` print as the agent's configuration. Values are now also
  rendered JSON-encodable: an agent registered with an explicit `logger_config`
  used to fail the whole `ps` response with
  `TypeError: Object of type LoggerConfig is not JSON serializable`.
- `AgentEntry.instance` guarded with `assert`, which `python -O` strips: the
  property then returned `None` and the failure surfaced later as an
  `AttributeError`. It raises `RuntimeError` now. `OMemory.get_group_agents()`
  went through it for every member of a group and therefore raised for any
  agent that was registered but not started; it skips them instead.
- A `PoolAgent` abandoned its inner orchestrator. `setup()` builds one,
  registers the pool's agents and starts it, and nothing ever stopped it: a
  pool that reached its limit or was stopped from the outside left its children
  running. For a `PoolThreadAgent` those are non-daemon threads in the same
  process, so they outlived the whole application. `on_close()` now shuts the
  inner orchestrator down.
- A `PoolAgent` holding more agents than the inner `max_workers` never started
  the ones beyond the limit. Reclaiming the slot of a finished agent — which is
  what starts the next queued one — happens in the `Orchestrator.join()` loop,
  and the pool never calls `join()` on its inner orchestrator. That pass is now
  `Orchestrator.reap_terminated_agents()` and `PoolAgent.runner()` calls it on
  every supervision cycle. The liveness check that ends the pool also went
  through `AgentEntry.instance`, which raises `AssertionError` for an agent
  still waiting in the queue.
- `Orchestrator.stop()` could not end a `RunMode.DAEMON` `join()`, although the
  `RunMode.DAEMON` documentation offers it as one of the two ways to shut the
  orchestrator down. The loop runs until `_shutdown_requested` is set, and only
  the CLI `shutdown` command set it, so a program that called `stop()` and
  waited on `join()` hung until someone poked a private attribute. `stop()` now
  raises the flag.
- Nothing released the resources the orchestrator itself owns.
  `OrchestratorEventBus.shutdown()` existed, documented as "call this method
  during orchestrator shutdown", and had no caller anywhere in the package, so
  the `EventManager`'s `ThreadPoolExecutor` stayed up after `join()` returned;
  the agent `MessageChannel` was never closed either, keeping a queue feeder
  thread and a pipe per orchestrator. Both are now released, and
  `EventManager` registers its `atexit` backstop through a `weakref` instead of
  a bound method, which used to keep every manager — and through its listeners
  the whole orchestrator — reachable until the process exited.
- `Orchestrator.join()` and `simple_join()` raised
  `AttributeError: 'Orchestrator' object has no attribute 'start_time'` when
  called without `start()`, after the shutdown had already run: `start_time`
  was only assigned in `start()`. It is now initialized in `__init__`.
- Enabling heartbeat monitoring silently deleted every plugin an agent
  declared. `OrchestratorHeartbeatPlugin.inject_agent_heartbeat_plugin()` did
  not inject: it built a fresh `AgentPlugin(heartbeat=...)` and returned that,
  discarding whatever it was given. Because `register_agent` passes the result
  to the agent constructor as `plugin=`, which takes precedence over the
  agent's own inner `Plugin` class, an agent declaring a `ZeroMQPubSub` started
  with no socket at all as soon as an `OrchestratorHeartbeatPlugin` was added
  to the orchestrator — and the warning it logged only fired when
  `custom_plugin` had been passed explicitly, so the usual case was silent. The
  heartbeat is now attached to the container the agent would have used, and an
  agent that declares its own `heartbeat` keeps that instance.
- Asking the event store for zero events returned the whole ring buffer. Every
  `last()` implementation ended in `return items[-n:]`, and `items[-0:]` is
  `items[0:]`: `pyorchestrate history --last 0`, `GET /api/history?last=0` and
  `event_bus.get_history(limit=0)` all answered with up to `history_max_events`
  records — 5000 by default — pushed over ZeroMQ and rendered into the CLI
  table. A negative `n` was worse still, returning a slice counted from the
  front of the buffer. A non-positive `n` now returns an empty list, in
  `RingBufferStore`, `BucketRingStore` and `EventStore` alike.
- `history-stats` never counted heartbeats, and printed a total that
  contradicted its own breakdown. `EventStore.stats()` read only the default
  ring buffer, but `record()` routes each event to its configured policy store
  and every orchestrator installs a `BucketRingStore` for `agent_heartbeat`
  (`Orchestrator.__init__`), so those events were counted nowhere:
  `history-stats` reported `Total Events: 8` above a breakdown summing to 4.
  The root cause was `BucketRingStore.stats()`, which raised
  `NotImplementedError` — the framework's own policy did not satisfy the
  `StorePolicy` interface documented for custom ones. It now keeps the same
  counters as `RingBufferStore`, and `EventStore.stats()` sums every store,
  skipping a custom policy that still raises rather than failing the query.
  The CLI labels the two figures for what they measure, since they legitimately
  diverge once a buffer evicts: `Default buffer` and `Retained in all buffers`
  count what is still held, `Event Type Breakdown (recorded since start)` counts
  everything recorded.
- Documented examples that raised `TypeError` when copied off the site. The
  `LogMonitorAgent` of `loopingagent.mdx` overrode `execute()`, which is
  `@final` on `LoopingAgent`, and never implemented the abstract `cycle()`, so
  it could not be instantiated; it now implements `cycle()`. The
  `WeatherCollector` of `project-initialization.mdx` subclassed
  `PeriodicProcessAgent[WCConfig]`, but the agent classes are not generic, and
  bound its configuration with `config = WCConfig`, which `__init__` overwrites
  — the custom config was silently ignored. It now uses `Config = WCConfig`.
  The manual `MyAgent` of `communication-plugins.mdx` declared
  `def __init__(self)`, which rejects every keyword `register_agent` passes;
  it now forwards `**kwargs`. `test/test_documented_examples.py` covers all
  three, and asserts the broken forms still fail.
- `project-initialization.mdx` told the reader to scaffold with
  `PyOrchestrate.cli start weather_collector`. `start` is a runtime command
  against a running orchestrator; the scaffolding command is
  `pyorchestrate create`. The page also showed a `config/` directory that the
  CLI never creates — it creates `models/` and `configurations/` — and placed
  `WCConfig` in `models/` while importing it from `configurations`.
- The `LoopingAgent` class diagram derived `BaseProcessAgent` and
  `BaseThreadAgent` from `LoopingAgent`. They derive from `BaseAgent`; the
  subclasses of `LoopingAgent` are `LoopingProcessAgent` and
  `LoopingThreadAgent`.
- `periodicagent.mdx` documented `execute` as `@abstractmethod` "to be
  overridden by the derived class", contradicting the section below it and the
  `@final` on `LoopingAgent.execute()`. `runner` is the method to implement.
- The `OrchestratorEvent.AGENT_HEARTBEAT` docstring said the event takes no
  arguments. `MessageRouter` emits it with `agent_name`, as the narrative pages
  already documented. `AgentEvent.AGENT_HEARTBEAT`, the agent-side event, does
  take no arguments and is unchanged.
- Two `#validation` links pointed at `/learn/agents/index#validation`, a
  heading that does not exist on that page. They now point at
  `/learn/config_and_validation#validation`.
- `README.md` described `PoolProcessAgent` and `PoolThreadAgent` as pools of
  worker processes and threads, and recommended `PoolProcessAgent` for
  distributing computation across processes — the opposite of what
  `poolagent.mdx` says. A `PoolAgent` supervises a declared group of child
  agents through an inner orchestrator; `process`/`thread` describes how the
  pool itself runs, not its children.
- The CLI pages still warned that `status AGENT_NAME` and `dependencies`
  "reference a removed source attribute and can return an internal error", and
  that routed lifecycle callbacks are missing from the event history. Both were
  fixed in 385e4db and 917cee1; `runtime-commands.mdx` had already been
  updated, `cli/index.mdx` and `cli/examples.mdx` had not.
- `validation.mdx` claimed the orchestrator starts only the agents that pass
  validation. All of them are started; the invalid one fails inside
  `BaseAgent.run()`, with its process already up, and terminates with
  `AgentTerminationStatus.ERROR`.
- `standalone-agent.mdx` ended by describing how the page registers a
  `WeatherCollector` with an orchestrator. The page defines a
  `SimpleCounterAgent` and demonstrates running without an orchestrator.
- A `ChannelHandler` nobody stopped could abort the process at exit instead of
  letting it end. Its polling thread is a daemon, so nothing waits for it: when
  the interpreter closed the channel underneath it, `receive()` raised
  `OSError: handle is closed`, the loop logged the error, and writing to
  `stderr` while the runtime was finalizing hit
  `_enter_buffered_busy: could not acquire lock` and killed the process with
  `SIGABRT`. That is what turned four of the last twelve CI runs red with the
  whole suite already passed, and it reaches any application embedding an
  orchestrator. A closed channel now ends the loop instead of being logged once
  per poll, an `atexit` hook signals and joins the handlers still running, and
  nothing is written to the log while the interpreter is finalizing.
- Agent lifecycle events never reached the event store. `MessageRouter` was
  built on the bare `EventManager`, so routed `agent_started`, `agent_ready`,
  `agent_heartbeat`, `agent_error` and `agent_terminated` triggered the
  registered callbacks but bypassed `OrchestratorEventBus.emit()` and therefore
  `EventStore`: CLI `history`, `history-stats`, `get_agent_timeline()` and the
  web history endpoint saw none of them. The router now receives the bus.
- `status AGENT_NAME` and `dependencies` returned an internal error for any
  agent. Both handlers read `orchestrator.dependencies`, an attribute removed
  when dependency handling moved into `DependencyGraph`; they now read
  `orchestrator.dependency_graph.dependencies`. The web interface endpoints
  `/api/agents/{agent_name}` and `/api/orchestrator/dependencies`, which
  delegate to the same handlers, are fixed with them.
- The `shutdown` command left every agent running. It only set
  `_shutdown_requested`, which made `Orchestrator.join()` leave its loop and go
  straight to closing the message router and finalizing plugins: agents
  survived with their service channel already closed, and non-daemon threads
  kept the interpreter alive. `join()` now stops every agent, waits for them
  within `agent_stop_timeout`, force-terminates surviving process agents and
  reports any thread agent that cannot be terminated, all before the channel
  handlers and the plugins are shut down.
- `PoolAgentConfig` declared its class default as `agent_entry` while the rest
  of the class used `agents_entry`. A `PoolAgent` without an explicit
  `agents_entry` raised `AttributeError` inside `setup()` instead of emitting
  the documented validation warning.
- `ZeroMQPair.finalize()` had an empty body and never released its socket or
  context, unlike the other four ZeroMQ plugins. Each agent shutdown leaked a
  file descriptor and an I/O thread.
- No `PoolAgent` could run under an orchestrator with the command interface
  enabled, which is the default. `setup()` built its inner `Orchestrator` with
  the default configuration, so every pool tried to bind the parent's
  `tcp://*:5555` and died with `Address already in use` before registering any
  child. The inner orchestrator is now built from
  `PoolAgentConfig.orchestrator_config`, and without one its command interface
  is disabled.
- `DependencyGraph.topological_sort()` wrote an empty list into
  `self.dependencies` for every agent it was asked to order. Since
  `Orchestrator.start()` sorts, from that point on the `dependencies` command
  (and `/api/orchestrator/dependencies`) reported every registered agent,
  against the documented payload, and `has_dependencies()` answered `True` for
  a graph holding no edge at all. Sorting now reads the graph through a local
  view, and `add_dependency()` with an empty list adds no node.
- `PoolAgent.setup()` passed its entries to `register_agent()` positionally, so
  each child's `ControlEvents` arrived as `custom_plugin`, its `StateEvents` as
  `control_events`, the real `state_events` was dropped and `AgentEntry.plugin`
  was never forwarded. The arguments are now passed by keyword.
- An agent killed by an invalid configuration left no trace beyond a log line.
  `BaseAgent.run()` caught `ConfigValidationError` without sending the
  `AGENT_ERROR` status its generic error branch sends, so the failure produced
  no `agent_error` record in the event store, no `OrchestratorEvent.AGENT_ERROR`
  callback and nothing in `history`. The validation message is now reported as
  `error_message`, and the log line finally includes it instead of dropping the
  exception.
- `ZeroMQPubSub`, `ZeroMQReqRep`, `ZeroMQPushPull` and `ZeroMQRouterDealer`
  raised `RuntimeError` from `finalize()` when `initialize()` had never run or
  had failed, since the `socket` property rejects an uninitialized socket. They
  now return early like `ZeroMQPair`. `PluginManager.finalize_plugins()` logs
  and swallows plugin exceptions, so the visible effect was log noise on
  shutdown rather than a crash.
- The two comments in `PeriodicTimer.wait()` described each other's branch:
  resetting the timer is what *drops* the accumulated delay, and keeping the
  absolute schedule is what compensates for it. The behaviour was always
  correct and is now covered by `test/test_periodic_timer.py`.

### Added

- `PoolAgentConfig.orchestrator_config`, the configuration of the orchestrator
  a pool creates for its children — use it to give the inner orchestrator a
  command port of its own.
- `examples/example_readiness_barrier.py`, the runnable version of the
  readiness barrier documented under "Ordering Is Not Readiness": a dependent
  agent waiting on an event its dependency sets. The page previously showed a
  single class, without the registration that shares the event.

- `Orchestrator.Config.agent_stop_timeout` (default `10.0`), the budget shared
  by all agents while shutdown waits for them to terminate.
- `WorkerPoolScheduler.shutdown_all()` and `AgentLifecycleManager.shutdown_all()`,
  the blocking counterparts of `stop_all()` used by the shutdown path. They
  return the names of the agents that are still alive afterwards.
- Documentation for `PoolAgent` (`PoolProcessAgent`, `PoolThreadAgent`) and for
  the four previously undocumented ZeroMQ plugins: `ZeroMQPushPull`,
  `ZeroMQRouterDealer`, `ZeroMQPair` and `ZeroMQPoller`.
- `PyOrchestrate.cli` and `PyOrchestrate.web_interface.server` in the generated
  API reference.
- `CHANGELOG.md`, `CONTRIBUTING.md`, `SECURITY.md` and issue/pull request
  templates.

## [0.2.0]

First versions tracked before this changelog existed. See the
[commit history](https://github.com/giulio333/PyOrchestrate/commits/main) for
details.

[Unreleased]: https://github.com/giulio333/PyOrchestrate/compare/v0.4.0a1...HEAD
[0.4.0a1]: https://github.com/giulio333/PyOrchestrate/releases/tag/v0.4.0a1
[0.3.0]: https://github.com/giulio333/PyOrchestrate/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/giulio333/PyOrchestrate/releases/tag/v0.2.0
