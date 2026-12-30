"""``pyorchestrate completion``: what the shell offers when Tab is pressed.

The script of each shell calls ``pyorchestrate __complete`` with the words typed so far,
the last of which is the one to complete. It prints a name for each line, a tab and what
the name is for.
"""

import argparse
from collections.abc import Iterable

from PyOrchestrate._cli_address import find_address
from PyOrchestrate._cli_help import COMMANDS
from PyOrchestrate._cli_names import names_for, quick_ask

SHELLS = ("bash", "zsh", "fish")
HIDDEN = "__complete"
"""The command the scripts call. It is in no help."""

_LEVELS = ("debug", "info", "warning", "error")

_SCRIPTS = {
    "bash": r"""# Add this line to ~/.bashrc:  eval "$(pyorchestrate completion bash)"
_pyorchestrate() {
    local name
    COMPREPLY=()
    while IFS=$'\t' read -r name _; do
        # Bash puts it on the line as it is: a name must not become a command.
        printf -v name '%q' "$name"
        COMPREPLY+=("$name")
    done < <(pyorchestrate __complete "${COMP_WORDS[@]:1:COMP_CWORD}" 2>/dev/null)
}
complete -o default -F _pyorchestrate pyorchestrate
""",
    "zsh": r"""#compdef pyorchestrate
# Add this line to ~/.zshrc, after compinit:  eval "$(pyorchestrate completion zsh)"
_pyorchestrate() {
    local line name
    local -a found
    while IFS= read -r line; do
        name=${line%%$'\t'*}
        found+=("${name//:/\\:}:${line#*$'\t'}")
    done < <(pyorchestrate __complete "${(@)words[2,CURRENT]}" 2>/dev/null)
    if (( $#found )); then
        _describe 'pyorchestrate' found
    else
        _files
    fi
}
compdef _pyorchestrate pyorchestrate
""",
    "fish": r"""# Add this line to ~/.config/fish/config.fish:  pyorchestrate completion fish | source
function __pyorchestrate_complete
    set -l typed (commandline -opc)
    set -l current (commandline -ct)
    set -l found (pyorchestrate __complete $typed[2..-1] "$current" 2>/dev/null)
    if test (count $found) -gt 0
        printf '%s\n' $found
    else
        __fish_complete_path "$current"
    end
end
complete -c pyorchestrate -f -a '(__pyorchestrate_complete)'
""",
}


def script(shell: str) -> str:
    """Return what ``shell`` has to load.

    Args:
        shell: One of :data:`SHELLS`.
    """
    return _SCRIPTS[shell]


def _starting(names: Iterable[str], start: str) -> dict[str, str]:
    return {name: "" for name in names if name.startswith(start)}


def commands_of(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}


def read_words(
    words: list[str], parser: argparse.ArgumentParser
) -> tuple[list[str], set[str], argparse.Action | None]:
    """Tell apart the words already typed after a command.

    Returns:
        The values of the arguments without a name, the names of the options, and the
        option that waits for its value, if the last word is one.
    """
    options = parser._option_string_actions
    values: list[str] = []
    seen: set[str] = set()
    waiting: argparse.Action | None = None
    for word in words:
        if waiting is not None:
            waiting = None
        elif word.startswith("-"):
            action = options.get(word.partition("=")[0])
            if action is None:
                continue
            seen.update(action.option_strings)
            if action.nargs != 0 and "=" not in word:
                waiting = action
        else:
            values.append(word)
    return values, seen, waiting


def _socket(words: list[str]) -> str | None:
    for index, word in enumerate(words[:-1]):
        if word == "--socket":
            return words[index + 1]
        if word.startswith("--socket="):
            return word.partition("=")[2]
    return None


def candidates(words: list[str], parser: argparse.ArgumentParser) -> dict[str, str]:
    """Return what may take the place of the last word, each with what it is for.

    Args:
        words: What was typed after the name of the program. The last one is to be
            completed, and it is empty after a space.
        parser: The parser of the CLI.
    """
    if not words:
        return {}
    *before, current = words
    if not before:
        if current.startswith("-"):
            return _starting(("--help", "--version"), current)
        return {
            name: about.summary
            for name, about in COMMANDS.items()
            if name.startswith(current)
        }
    command, *typed = before
    chosen = commands_of(parser).get(command)
    if chosen is None:
        return {}
    values, seen, waiting = read_words(typed, chosen)
    if waiting is not None:
        if waiting.dest == "level":
            return _starting(_LEVELS, current.lower())
        return _starting(map(str, waiting.choices or ()), current)
    if current.startswith("-"):
        return {
            # The long name says what it is.
            action.option_strings[-1]: (action.help or "") % vars(action)
            for action in chosen._actions
            if action.option_strings
            and action.option_strings[-1].startswith(current)
            and not seen & set(action.option_strings)
        }
    arguments = [action for action in chosen._actions if not action.option_strings]
    if len(values) >= len(arguments):
        return {}
    if choices := arguments[len(values)].choices:
        return _starting(map(str, choices), current)
    if values and command != "invoke":
        return {}
    names = names_for(command, quick_ask(find_address(_socket(typed)).url), *values)
    return _starting(names.known, current) if names else {}


def print_candidates(words: list[str], parser: argparse.ArgumentParser) -> None:
    """Carry out ``__complete``. Whatever goes wrong, a prompt is no place to say it.

    Args:
        words: As for :func:`candidates`.
        parser: The parser of the CLI.
    """
    try:
        found = candidates(words, parser)
    except Exception:
        return
    for name, about in found.items():
        print(f"{name}\t{about}")
