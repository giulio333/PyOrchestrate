# Contributing to PyOrchestrate

Thanks for taking the time to contribute. This document covers what you need to
know to get a change merged.

## Language

**The repository is in English** — code, comments, docstrings, documentation
pages, commit messages and issues. Contributions in other languages will be
asked to be translated before review. The one exception is `docs/it/`, the
Italian version of the documentation: see
[`docs/TRANSLATIONS.md`](docs/TRANSLATIONS.md).

## Development environment

The project uses [uv](https://docs.astral.sh/uv/). It creates the virtual
environment from `uv.lock`, so everyone gets the same versions:

```bash
uv sync --extra web    # dependencies + web extra + dev group
uv run pytest -n auto  # the whole suite, in parallel
```

- The `web` extra brings in `fastapi`, `uvicorn` and `pydantic`, needed only by
  `PyOrchestrate/web_interface/`.
- The `dev` group (pytest, pytest-xdist, black, flake8, pylint, coverage, sphinx) is
  installed by default, so `uv run <tool>` works with no extra flags.
- Do not install dependencies with `pip` on your host: `uv run` handles it.

Target Python is the version in `.python-version` (3.13). CI runs the suite on
3.11, 3.12 and 3.13, so avoid syntax newer than 3.11.

### Web console

The pages of `pyorchestrate-web` are built from `frontend/` with the Node
version in `frontend/.nvmrc`. The build in `PyOrchestrate/web_interface/app/`
is committed, so users need no Node: when you change `frontend/`, rebuild and
commit both together. CI fails if they differ.

```bash
cd frontend
npm ci
npm run dev      # proxies /api and /manifest to pyorchestrate-web on 127.0.0.1:8000
npm run check    # types, lint, unit tests
npm run build
npm run e2e      # browser tests; needs Google Chrome and `uv sync --extra web`
npm run screenshots  # the console pictures of the docs: 11 min, port 5555
```

## Before you open a pull request

Run what CI runs:

```bash
uv run black --check --diff .   # CI verifies formatting, it does not fix it
uv run flake8 . --count --select=E9,F63,F7,F82,F401,F811,F841 --show-source --statistics
uv run mypy                     # reads [tool.mypy]: the package must stay clean
uv run pytest -n auto
```

The package ships its type annotations (`PyOrchestrate/py.typed`), so a type
checker in a user's project reads them and a wrong annotation becomes their
error. `mypy` is pinned in the `dev` group: a floating type checker fails the
build on its own release day rather than on your commit.

Formatting is not negotiable in CI: `black --check` fails the build. The style
is pinned in `[tool.black]` (line length 88, target py311) so it does not
depend on which black version your machine has.

## Tests

Prefer integration tests over mocks: start a real orchestrator with real
agents and assert on the observable outcome. Tests live in `test/`.

```bash
uv run pytest test/test_rollout.py       # one file, while you work on it
uv run pytest -n auto -m "not slow"      # most of the suite, in half the time
uv run pytest -n auto                    # everything, before you push
```

There is one group, `slow`: tests that start programs or wait for real time. Mark a
test that takes more than about two seconds, or a file whose tests take half a second
each, with `@pytest.mark.slow` or `pytestmark = pytest.mark.slow`. CI runs every test
and lists the 20 slowest. What a test is about is told by its file, not by a group.

The tests run in parallel, next to each other and to whatever else is on the computer,
so a test:

- takes its address from the `address` fixture, or from `free_address()` or
  `free_port()` in `test/submitting.py`: never a fixed port, nor a free one that it
  asks the system for, which another test may get too;
- waits for a condition with a generous limit, not for a time that is usually enough;
- compares a duration only with something much longer, such as the timeout it must
  not reach.

## Plugins shipped with the package

A plugin in `PyOrchestrate/core/plugins/` does what
[Writing a plugin](docs/learn/agents/plugins/writing-a-plugin.mdx) asks of every
plugin, its good habits included, and also:

- its dependency is in an extra of its own, and is imported in `initialize()`;
- it is typed and documented with docstrings, and exported from
  `PyOrchestrate.core.plugins`;
- it is in `sphinx/plugins.rst`;
- when it is a plugin of agents, it passes `check_plugin()` in
  `test/test_check_plugin.py`;
- it has tests in `test/`, a page in English and Italian, and a changelog entry.

## Dependencies

Core dependencies are only what the package actually imports. Before adding
one, check whether it belongs in an extra instead — the `web` extra exists
precisely because the web interface should not be everyone's problem.

After changing `pyproject.toml`:

```bash
uv lock
uv export --format requirements-txt --all-extras --no-dev --no-emit-project \
  --output-file requirements.txt
```

`requirements.txt` is generated, never edited by hand. Dependabot reads both it
and `uv.lock`, so an updated lock with a stale export leaves alerts open.

Dependabot also reads `frontend/package-lock.json`. The build of the web console
is committed: after an update that changes the bundle, and after a merge that
touches `frontend/`, run `npm run build` in `frontend/` and commit the result.

## Documentation

The docs are a [Mintlify](https://mintlify.com) site in `docs/`, deployed on
every push to `main`. A few rules that are easy to get wrong:

- **Pages are `.mdx`, never `.md`.** In `.md`, Mintlify does not render
  components: `<Tip>`, `<Warning>` and `<Card>` come out as raw text or vanish.
- **Every page needs a `title` in the frontmatter.**
- **Links and images use absolute paths from the docs root, without the
  extension:** `/learn/agents/index`, not `./index.mdx`.
- **Every page must be listed in `docs/docs.json`**, otherwise it exists but is
  unreachable.
- **Import public names from their public path**, never from `PyOrchestrate.core`:
  [Imports](https://pyorchestrate.mintlify.app/learn/introduction/imports) lists them.

Preview locally, clearing the cache first — the dev server keeps the previous
build and will happily show you stale content:

```bash
rm -rf docs/.mint
cd docs
npx mint dev
npx mint broken-links
```

### API reference

The API Reference tab is generated from docstrings, not written by hand:

```bash
./scripts/build_api_reference.sh
```

- Run it with the Python version in `.python-version` (3.13), the same as CI.
  Autodoc renders signatures inherited from the standard library, and those
  change between versions: a different interpreter makes the artifact flip back
  and forth on every build.
- **The Sphinx build must stay at zero warnings.** If warnings appear after
  your change, your change introduced them. In particular, do not add
  `Methods:` sections to docstrings, and put examples in ```` ```python ````
  fences.
- New modules must be added to a file in `sphinx/` or they will not appear.
- Commit the regenerated `docs/sdk-artifacts/` along with your docstring
  change.

Narrative pages should **link to the API reference for signatures and
parameters** rather than restating them. Hand-copied signatures are how the
documentation ends up describing methods that no longer exist.

## Changelog

User-visible changes go in `CHANGELOG.md`, under `[Unreleased]`. Mark anything
that breaks an existing user's code as **Breaking**.

## Releasing

For maintainers. `.github/workflows/publish.yml` builds the package, tries it and
publishes it, with no token stored anywhere: PyPI trusts the workflow.

1. In a pull request, set the version in `pyproject.toml`, run `uv lock`, and close
   `[Unreleased]` in `CHANGELOG.md` as a dated section, with a new empty one above it.
   Update the table of `SECURITY.md` when the minor version changes. An alpha is
   `0.4.0a1`, a release candidate `0.4.0rc1`.
2. Once it is merged and the checks of that commit are green, create a GitHub release on
   it, with the tag `v` and the version, as `v0.4.0a1`. Mark it as a pre-release if it is
   one. The tag starts the publication on PyPI, then gives the number to the Docker image
   that those checks made.

PyPI never takes the same version twice, not even after it is deleted: a mistake needs a
new number.

## Commit messages

Follow the existing convention, in English:

```
type: short description in the imperative

feat, fix, docs, style, refactor, test, ci, chore
```
