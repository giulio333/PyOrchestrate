# PyOrchestrate

Python framework for orchestrating multi-process and multi-thread applications
built out of agents. The package is `PyOrchestrate/`, the test suite `test/`,
the documentation site `docs/`, the Sphinx sources behind the API reference
`sphinx/`.

Alpha. Requires Python >= 3.11; development happens on the
version in `.python-version` (3.13) and CI runs the suite on 3.11, 3.12 and
3.13 — so no syntax newer than 3.11.

## Language

**Everything in this repository is in English**: code, comments, docstrings,
documentation pages, commit messages, changelog entries, issue and pull request
text. This applies to what you write too, whatever language the conversation is
being held in. `CONTRIBUTING.md` states the policy for humans — contributions
in other languages are sent back for translation — and it applies to you too.
The one exception is `docs/it/`, the Italian version of the documentation pages:
English is the source, and a page that has an Italian version changes in both
languages together.

## Code and documentation ship together

**A behaviour change is not finished until its documentation is updated in the
same change.** Whatever the trigger — an issue, a pull request, a drive-by fix
— anything that touches `PyOrchestrate/` carries with it:

1. the narrative pages under `docs/` that describe that behaviour, and their
   Italian versions in `docs/it/`. Grep the docs for the class, method or CLI
   command you touched rather than assuming nothing covers it;
2. an entry in `CHANGELOG.md` under `[Unreleased]`, marked **Breaking** when it
   breaks code a user already wrote;
3. the updated docstrings and the regenerated `docs/sdk-artifacts/` (see
   [Documentation](#documentation));
4. tests in `test/`.

Deferring the documentation "to a follow-up PR" is how the site came to
describe `OMemory` methods that did not exist. The recent history is the
standard to match: a fix commit touches the source, the test, the page and the
changelog in one go.

When a change removes or renames something, search `docs/` for the old name.
Stale mentions and warnings that are no longer true on otherwise unrelated
pages are the usual leftovers — several commits exist for no other reason than
cleaning those up afterwards.

## Architecture

An `Orchestrator` owns the lifecycle of isolated execution units (`Agent`s),
each running in its own process or thread. Its internals live in
`PyOrchestrate/core/orchestrator/` and are wired together in `Orchestrator`:

| Component | Role |
| --- | --- |
| `WorkloadController` | desired state, admission order, and retries |
| `AgentLifecycleManager` | start, stop and restart of the individual agent |
| `WorkerPoolScheduler` | exact-key worker slot reservations |
| `OrchestratorEventBus` + `EventStore` | emission and history of the events |
| `AgentHub` (`PyOrchestrate/core/utilities/agent_line.py`) | the line with each agent, for the messages of both directions, the classes in `PyOrchestrate/core/messages.py`; an agent holds its end as an `AgentLink` |
| `MessageRouter` | inbound agent messages, routed by their class to the bus, the broker or the workload state |
| `LogCollector` (`PyOrchestrate/core/logs/`) | what agents write with `self.logger`, over a channel of its own |
| `CommandInterface` | the ZeroMQ endpoint the CLI and the web interface talk to: a `CommandServer`, which `client.py` reaches with a `CommandConnection` (`PyOrchestrate/core/utilities/messaging.py`) |
| `PluginManager` | orchestrator-level plugins |
| `OMemory` | runtime entries and their lifecycle state |

Agents live in `PyOrchestrate/core/agent/`, each in a `Process` and a `Thread`
flavour: `BaseAgent` (`setup` / `execute` / `on_stop`), `ConsumerAgent`
(`receive` / `handle`, one message at a time, generic in its type), `LoopingAgent`
(`cycle`, continuous), `PeriodicAgent` (`runner`, on a schedule), `AsyncAgent`
(`async def routine`, cancelled at a stop), `PoolAgent`
(supervises child agents through an inner orchestrator; custom work goes in
`pre_runner` / `post_runner`), `ProgramAgent` (`command`, a program that is not
written in Python; `running_program.py` holds it and its process group). What runs
behind each hook is `@final` and must not be overridden: `ConsumerAgent.execute`,
`LoopingAgent.execute`, `PeriodicAgent.cycle`, `AsyncAgent.execute`,
`PoolAgent.runner`, `ProgramAgent.execute`. `@final` is only enforced by a type checker —
at runtime an override silently replaces the limits, the timer or the pool supervision.
What `agents` and the Agents pages of the console tell of a class comes from
`description.py` and `checks.py`, which read the class without running it; the hooks of
each template and what they do are listed in `template_info.py`, and a test fails when a
template changes and the table does not. `PoolProcessAgent` and
`PoolThreadAgent` are resolved lazily via PEP 562 in
`core/agent/__init__.py`: `pool_agent` imports `Orchestrator`, which imports
`base_agent`, so an eager import would hit a partially initialised module.

Communication plugins (`ZeroMQPubSub`, `ZeroMQReqRep`, `ZeroMQPushPull`,
`ZeroMQRouterDealer`, `ZeroMQPair`, `ZeroMQPoller`) and the heartbeat plugins
live in `PyOrchestrate/core/plugins/`.

Conventions that silently break things when ignored:

- **A plugin follows `docs/learn/agents/plugins/writing-a-plugin.mdx`**; one shipped in
  `PyOrchestrate/core/plugins/` also the requirements in `CONTRIBUTING.md`.
- **A hook works with or without `super()`, wherever the call is.** What a template
  does in `setup` and `on_close`, such as the timer of `PeriodicAgent` and the inner
  orchestrator of `PoolAgent`, goes in `_pyorchestrate_open` and
  `_pyorchestrate_close`: they run once, called by the hook of the base class or,
  after the hook, by `run()`. Never put it in the hook itself.
  `test/test_hooks_without_super.py` checks both forms.
- **Configuration goes in the inner `Config` class, plugins in the inner
  `Plugin` class**, both re-declared with their type annotation
  (`config: Config`, `plugin: Plugin`). This is the framework's public shape,
  not a stylistic preference.
- **A public name has one import path, without `core`**: `PyOrchestrate`,
  `PyOrchestrate.agent`, `.config` or `.plugins`. `test/test_public_imports.py` lists them
  all; a new one goes there, in its module and in `docs/learn/introduction/imports.mdx`.
  Documentation and examples never teach `core` for a name that has a public path, and a
  path that was published does not change: tutorials and videos show it. Inside the
  package, import from `core`.
- **The package is `pyorchestrate-framework`, the import is `PyOrchestrate`.** PyPI refuses
  the second as a package name, too similar to `py-orchestrate`, another project. What tells
  a user to install takes the name from `PyOrchestrate/_install.py`.
- **The version number has one source**, `pyproject.toml`, exposed as
  `PyOrchestrate.__version__`. Never write the literal anywhere else.
- **The annotations are shipped** (`PyOrchestrate/py.typed`), so a type checker
  in a user's project reads them: a wrong one is their error, not just ours.
  `uv run mypy` must stay clean, and it is a required check in CI.

The CLI (`pyorchestrate`, `PyOrchestrate/cli.py`) exposes `create`, `status`, `logs`, `ps`,
`workloads`, `workload-status`, `scale`, `cancel`, `run-job`, `reported-state`,
`commands`, `capabilities`, `invoke`, `shutdown`, `history`,
`history-stats`, `stats` and `agents`, all but `create` speaking to `CommandInterface` over
ZeroMQ. Its parts are the `_cli_*.py` modules beside it. What a command prints goes through
`show()` of `_cli_screen.py`, never `print()`: it has the colors, which only tell a state,
and the plain text of a pipe. A new command needs an entry in `COMMANDS` of `_cli_help.py`,
with examples that a test parses.
`validate` and `run` are local: they compile a YAML manifest into the public
specs (`PyOrchestrate/manifest/`) and run it in the foreground. `apply` sends a
changed manifest to that process, where `ManifestRuntime` applies the difference.
`create` lives in `PyOrchestrate/scaffold/`: its templates end in `.tmpl`, and
`test/test_scaffold.py` generates and runs every variant.
`pyorchestrate-web` serves the FastAPI interface in
`PyOrchestrate/web_interface/`. The `/manifest` page of the console
(`frontend/src/pages/Manifest/`) keeps the draft as YAML text: a JSON number would
lose the difference between `10.0` and `10`. `frontend/e2e/manifest*.spec.ts` drive it
in Chrome. Its index knows a section or a resource of the form by its `place`: a new kind
needs one, and an entry in `entries.ts`. The `/map` page (`pages/Map/`) is three pure steps,
`model.ts`, `layout.ts` and `sentences.ts`, under components that decide nothing: a place
must never depend on state or traffic, which `layout.test.ts` checks.

## Working on the code

```bash
uv sync --extra web      # dependencies, web extra and dev group into .venv
uv run pytest -n auto
```

Before pushing, run what CI runs — the four of them, in this order:

```bash
uv run black --check --diff .    # CI verifies formatting, it does not fix it
uv run flake8 . --count --select=E9,F63,F7,F82,F401,F811,F841 --show-source --statistics
uv run mypy                      # reads [tool.mypy]: the package must stay clean
uv run pytest -n auto
```

`black --check` fails the build; the style is pinned in `[tool.black]` (line
length 88, target py311) so it does not depend on the version installed on the
machine. `flake8` reads `.flake8`, which excludes `.venv` — `uv` creates it
inside the project, and without the exclude a local `flake8 .` reports some
sixty findings from third-party sources while CI, which has no `.venv`, reports
none.

**This repo has no devcontainer, and the global "run the tests in the
devcontainer" rule does not apply here.** `.devcontainer/devcontainer.json` was
removed: it declared only `tasks`, with no `image` or `build`, so it defined no
environment and could not be started — following it literally left you stuck.
The isolation comes from `uv`, which rebuilds `.venv` from `uv.lock` without
touching the system interpreter. Do not install dependencies with `pip` on the
host: `uv run` does it by itself in the project venv.

Prefer integration tests over mocks: start a real orchestrator with real agents
and assert on the observable outcome.

While working, run only the files of what you touched; `-n auto -m "not slow"` is the
quick group, and the whole suite runs once, before pushing. Tests run in parallel: no
fixed port (use the `address` fixture), no `sleep` that is only usually enough. The
rules, and when to mark a test `slow`, are in "Tests" of `CONTRIBUTING.md`.

## Web console

`frontend/` is the source of the console `pyorchestrate-web` serves (React,
TypeScript, Vite; Node from `frontend/.nvmrc`). **Its build,
`PyOrchestrate/web_interface/app/`, is committed**, so installing the package
needs no Node: never edit it by hand, and after any change to `frontend/` that
ends up in it, run `npm run build` and commit the result with the change. From
`frontend/`:

```bash
npm ci
npm run dev      # proxies /api to pyorchestrate-web on 127.0.0.1:8000
npm run check    # types, lint, unit tests
npm run build
npm run e2e      # browser tests: a real orchestrator, installed Chrome
npm run screenshots  # the pictures of the docs, from a real orchestrator
```

The CSP of the pages allows no inline script or style and no `data:` URL.
Production dependencies are kept to the five in `package.json`, their licenses
in `frontend/public/THIRD_PARTY_LICENSES.txt`.

## Documentation

The docs are a [Mintlify](https://mintlify.com) site in `docs/`, deployed
automatically on every push to `main`, plus an API Reference tab generated from
the docstrings by Sphinx. **Load the `documentation` skill before editing
anything under `docs/`, `sphinx/` or the docstrings** — it carries the build
and preview commands and the failure modes that cost hours when rediscovered
from scratch (stale `.mint` cache, `mint` CLI version, `broken-links` false
positives), and the rules for how a page is written, translated and illustrated.

The five rules that are worth having in mind at all times:

- **Pages are `.mdx`, never `.md`.** In `.md`, Mintlify does not render
  components: `<Tip>`, `<Warning>` and `<Card>` come out as raw text or vanish,
  and it is only visible once deployed.
- **Every page has a `title` in the frontmatter and an entry in
  `docs/docs.json`**, otherwise it exists but is unreachable.
- **Links and images use absolute paths from the docs root, without the
  extension:** `/learn/agents/index`, not `./index.mdx`.
- **Narrative pages link to the API reference for signatures and parameters**
  (`/api/agent`, `/api/plugins`, …) instead of restating them. A signature
  copied by hand into an `.mdx` is a second place it can drift from the code.
- **Python snippets are tested** by `test/test_docs_snippets.py`: imports,
  mypy on every complete snippet, and the keywords passed to framework
  `Config(...)` classes. A snippet a reader copies must type-check.

After changing docstrings, regenerate the artifact with
`./scripts/build_api_reference.sh` using Python 3.13 and commit
`docs/sdk-artifacts/` alongside the change. New modules must be added to a
`.rst` in `sphinx/` or they will not show up at all. The Sphinx build must stay
at zero warnings.

## Dependencies

- **Core** (`[project.dependencies]`): only what the package actually imports —
  `loguru`, `psutil`, `pyzmq`, and `rich` for the CLI: nothing under `core/` or
  `utilities/` imports it, so a program with agents does not load it. Before adding one, check whether it belongs in an extra instead.
- **Extra `web`**: `fastapi`, `uvicorn`, `pydantic`, used solely by
  `PyOrchestrate/web_interface/`. Without the extra the web interface is not
  importable: if you add a test or a module touching it, remember CI installs
  `pip install -e ".[web,mcp,manifest]"`.
- **Extra `manifest`**: `pyyaml`, used solely by `PyOrchestrate/manifest/` and
  imported only when YAML is read or written, by the CLI or by the `/manifest` page.
- **Group `dev`** (`[dependency-groups]`, PEP 735): pytest, pytest-xdist, black, flake8,
  mypy, pylint, coverage, sphinx. `uv` installs it by default, so `uv run pytest`
  needs no flags. It replaced `requirements-dev.txt`.
- `requirements.txt` is **generated**, never hand-edited. Regenerate it after
  every `uv lock` with the command annotated on its first line. Dependabot reads
  it and `uv.lock`, so an updated lock with a stale export leaves alerts open.
- Dependabot also reads `frontend/package-lock.json`. An update that changes the
  bundle, like any merge that touches `frontend/`, needs `npm run build` and the
  result committed: see [Web console](#web-console).

## One place for the conventions

This file and the skills under `.claude/skills/` are the only guidance for
assistants in this repo. A parallel set of Copilot files under `.github/`
(`copilot-instructions.md`, `instructions/`, `context/`, `chatmodes/`, 3,672
lines) was removed for a reason worth remembering: nothing kept it in sync, and
by the end it taught four imports that raise `ImportError` — including a
`HeartbeatPlugin` that never existed — in snippets written to be copied. Do not
recreate a second copy of these conventions. If a tool needs its own file, make
it point here rather than restate.
