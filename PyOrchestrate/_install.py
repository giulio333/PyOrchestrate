"""What to type to install PyOrchestrate, which is not on PyPI yet."""

_REPOSITORY = "git+https://github.com/giulio333/PyOrchestrate.git"


def requirement(*extras: str) -> str:
    """PyOrchestrate with these extras, as an installer takes it."""
    names = f"[{','.join(extras)}]" if extras else ""
    return f"PyOrchestrate{names} @ {_REPOSITORY}"


def install_command(*extras: str) -> str:
    """The command that installs PyOrchestrate with these extras."""
    return f'pip install "{requirement(*extras)}"'
