"""Report Italian translations whose English sources need review."""

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


def main() -> None:
    sources = json.loads((DOCS / "translation-sources.json").read_text())
    messages = []
    for relative, expected in sources.items():
        source = DOCS / relative
        translated = DOCS / "it" / relative
        if not source.is_file() or not translated.is_file():
            messages.append(f"Missing source or translation: {relative}")
        elif hashlib.sha256(source.read_bytes()).hexdigest() != expected:
            messages.append(f"Review Italian translation: {relative}")
    result = (
        "\n".join(f"- {message}" for message in messages)
        or "No translations need review."
    )
    print(result)
    import os

    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as output:
            output.write(f"## Italian documentation\n\n{result}\n")
    for message in messages:
        print(f"::warning::{message}")


if __name__ == "__main__":
    main()
