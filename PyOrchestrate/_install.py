"""What to type to install PyOrchestrate."""

PACKAGE = "pyorchestrate-framework"
"""The name on PyPI, where ``PyOrchestrate`` is too similar to another project."""


def requirement(*extras: str) -> str:
    """PyOrchestrate with these extras, as an installer takes it."""
    return f"{PACKAGE}[{','.join(extras)}]" if extras else PACKAGE


def install_command(*extras: str) -> str:
    """The command that installs PyOrchestrate with these extras."""
    return f'pip install "{requirement(*extras)}"'
