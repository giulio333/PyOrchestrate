"""Turn the choices of ``pyorchestrate create`` into the files of a project."""

from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
import re
from string import Template
import unicodedata

from PyOrchestrate._install import requirement

DEFAULT_COMMAND_PORT = 5555
GATEWAY_PORT = 8001

KEPT = frozenset({".gitignore", "README.md", "pyproject.toml"})
"""Files that stay as they are when the directory already has them."""

_AGENTS = {
    "periodic": {
        "base": "PeriodicThreadAgent",
        "hook": "runner",
        "summary": "Logs a greeting at every interval.",
        "interval": "        execution_interval: float = 5.0\n",
    },
    "looping": {
        "base": "LoopingThreadAgent",
        "hook": "cycle",
        "summary": "Logs a greeting again and again.",
        "interval": "        min_interval: float = 1.0\n",
    },
    "base": {
        "base": "BaseThreadAgent",
        "hook": "execute",
        "summary": "Logs a greeting once.",
        "interval": "",
    },
}


@dataclass(frozen=True)
class ProjectOptions:
    """What the author of a new project chose.

    Args:
        name: The name of the project, any text.
        template: ``"manifest"`` to start from a YAML file, ``"python"`` from a script.
        agent: The kind of the first agent: ``"periodic"``, ``"looping"`` or ``"base"``.
        gateway: Whether the agent answers over HTTP. Not with ``"base"``, which
            becomes a Job.
        allow: The preset of the commands clients may run.
        port: The port of the command interface.
        full: Whether to add the plugin, the test and the files around the code.
    """

    name: str = "my_project"
    template: str = "manifest"
    agent: str = "periodic"
    gateway: bool = False
    allow: str = "development"
    port: int = DEFAULT_COMMAND_PORT
    full: bool = True

    @property
    def entry(self) -> str:
        """The file that says what runs."""
        return "orchestrator.yaml" if self.template == "manifest" else "starter.py"

    @property
    def start(self) -> str:
        """The command that starts the project."""
        manifest = self.template == "manifest"
        return "pyorchestrate run" if manifest else "python starter.py"

    @property
    def socket(self) -> str:
        """The option that gives the commands the address, empty if they find it."""
        if self.template == "manifest" or self.port == DEFAULT_COMMAND_PORT:
            return ""
        return f" --socket tcp://127.0.0.1:{self.port}"

    @property
    def extras(self) -> tuple[str, ...]:
        """The extras of PyOrchestrate the project needs."""
        needed = {"manifest": self.template == "manifest", "web": self.gateway}
        return tuple(extra for extra, wanted in needed.items() if wanted)

    @property
    def requirement(self) -> str:
        """PyOrchestrate with these extras, as an installer takes it."""
        return requirement(*self.extras)


class ProjectConflictError(Exception):
    """The directory already has files the project would write.

    Attributes:
        paths: The files, relative to the directory.
    """

    def __init__(self, paths: list[str]):
        super().__init__(f"already there: {', '.join(paths)}")
        self.paths = paths


def _fill(template: str, **values: object) -> str:
    source = files("PyOrchestrate.scaffold") / "templates" / f"{template}.tmpl"
    return Template(source.read_text(encoding="utf-8")).substitute(values)


def _agent(options: ProjectOptions) -> str:
    gateway = options.gateway
    base = _AGENTS[options.agent]["base"]
    return (
        _fill(
            "hello.py",
            **_AGENTS[options.agent],
            entry=options.entry,
            message="self.greet()" if gateway else 'f"Hello, {self.config.name}!"',
            imports=base + (", capability" if gateway else ""),
            capability=_fill("capability.py") if gateway else "",
        ).rstrip()
        + "\n"
    )


def _manifest(options: ProjectOptions) -> str:
    kind = "job" if options.agent == "base" else "deployment"
    return (
        _fill(
            "orchestrator.yaml",
            port=options.port,
            allow=options.allow,
            workload=_fill(f"manifest_{kind}.yaml"),
            gateway=_fill("manifest_gateway.yaml") if options.gateway else "",
        ).rstrip()
        + "\n"
    )


def _starter(options: ProjectOptions) -> str:
    names = ["Orchestrator", "RunMode"]
    job = options.agent == "base"
    names.append("JobSpec" if job else "DeploymentSpec")
    workload = [
        (
            'orchestrator.apply(JobSpec("hello", HelloAgent))'
            if job
            else 'orchestrator.apply(DeploymentSpec("hello", HelloAgent, replicas=1))'
        )
    ]
    imports = f"from PyOrchestrate import {', '.join(sorted(names))}"
    if options.gateway:
        names += ["GatewayConfig", "RouteSpec", "ServiceSpec"]
        listed = "".join(f"    {name},\n" for name in sorted(names))
        imports = f"from PyOrchestrate import (\n{listed})"
        workload.append('orchestrator.apply_service(ServiceSpec("hello", "hello"))')
    return _fill(
        "starter.py",
        imports=imports,
        port=options.port,
        allow=options.allow,
        gateway=_fill("starter_gateway.py") if options.gateway else "",
        workload="\n".join(f"        {line}" for line in workload),
    )


def _commands(options: ProjectOptions) -> str:
    """List the commands the permissions allow, one for each line of the README."""
    commands = [("ps", "the agents and their state"), ("status", "a report")]
    if options.agent == "base":
        commands.insert(0, ("workloads", "the Job and its result"))
    if options.allow == "development":
        if options.agent == "base":
            commands.append(("run-job hello", "run the Job again"))
        else:
            commands.append(("scale hello 2", "run two replicas"))
        if options.template == "manifest":
            commands.append(("apply", "apply changed settings"))
        commands.append(("shutdown", "stop the project"))
    lines = [(f"pyorchestrate {name}{options.socket}", what) for name, what in commands]
    width = max(len(command) for command, _ in lines)
    return "\n".join(f"{command:<{width}}  # {what}" for command, what in lines)


def _readme(options: ProjectOptions) -> str:
    manifest = options.template == "manifest"
    return _fill(
        "README.md",
        name=options.name,
        entry=options.entry,
        entry_role=(
            "which agents run, how many and with which settings."
            if manifest
            else "starts the orchestrator and says which agents run."
        ),
        requirement=options.requirement,
        start=options.start,
        commands=_commands(options),
        gateway=_fill("README_gateway.md") if options.gateway else "",
        allow_field="`allow`" if manifest else "`allowed_commands`",
        allow_console=(
            f"allow: {{cli: {options.allow}, console: development}}"
            if manifest
            else f'allowed_commands={{"cli": "{options.allow}", '
            '"console": "development"}'
        ),
        new_port=(
            ", where\n  the commands above read it"
            if manifest
            else ", then pass\n  `--socket tcp://127.0.0.1:PORT` to the commands above"
        ),
    )


def _package_name(name: str) -> str:
    """Reduce any text to a name ``pyproject.toml`` accepts."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-") or "project"


def render(options: ProjectOptions) -> dict[str, str]:
    """Make the files of a project, without writing them.

    Args:
        options: What the author chose.

    Returns:
        The text of each file by its path, relative and with ``/``.
    """
    entry = _manifest if options.template == "manifest" else _starter
    project = {
        "agents/__init__.py": _fill("agents_init.py"),
        "agents/hello.py": _agent(options),
        options.entry: entry(options),
    }
    if options.full:
        limit = {
            "periodic": "limit=1, execution_interval=0.1",
            "looping": "limit=1",
            "base": "",
        }[options.agent]
        project |= {
            "plugins/__init__.py": _fill("plugins_init.py"),
            "plugins/example.py": _fill(
                "example.py", base=_AGENTS[options.agent]["base"]
            ),
            "tests/test_hello.py": _fill("test_hello.py", limit=limit),
            "pyproject.toml": _fill(
                "pyproject.toml",
                package=_package_name(options.name),
                requirement=options.requirement,
            ),
            ".gitignore": _fill("gitignore"),
            "README.md": _readme(options),
        }
    return project


def _conflicts(directory: Path, paths: list[str]) -> list[str]:
    """Find what is in the way: files to write, or files where a directory goes."""
    found = set()
    for path in paths:
        target = directory / path
        if target.exists() or target.is_symlink():
            found.add(path)
        parent = Path(path).parent
        if parent != Path(".") and not (directory / parent).is_dir():
            if (directory / parent).exists() or (directory / parent).is_symlink():
                found.add(parent.as_posix())
    for path in paths:
        # A package hides the module of the same name.
        module = f"{Path(path).parent}.py"
        if path.endswith("/__init__.py") and (directory / module).exists():
            found.add(module)
    return sorted(found)


def write_project(directory: Path, options: ProjectOptions) -> list[str]:
    """Write a project, or nothing when a file of it is already there.

    Args:
        directory: Where the project goes. It is created when missing.
        options: What the author chose.

    Returns:
        The files left as they were, among ``.gitignore``, ``README.md`` and
        ``pyproject.toml``.

    Raises:
        ProjectConflictError: If any other file is already there.
    """
    project = render(options)
    kept = [
        path
        for path in sorted(KEPT & project.keys())
        if (directory / path).exists() or (directory / path).is_symlink()
    ]
    for path in kept:
        del project[path]
    if conflicts := _conflicts(directory, list(project)):
        raise ProjectConflictError(conflicts)
    for path, text in project.items():
        target = directory / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as file:
            file.write(text)
    return kept
