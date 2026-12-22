# YAML manifest

An agent checks the free space of a disk every few seconds, logs a warning when
it is low, and answers over HTTP with the latest reading.

- `agents.py` says **how** the check works.
- `orchestrator.yaml` says **which** disk, how often, and the warning threshold.

Run these from this directory. Check the file:

```bash
uv run --extra manifest pyorchestrate validate -f orchestrator.yaml --agents agents
```

Start it, and stop it with Ctrl+C:

```bash
uv run --extra manifest --extra web pyorchestrate run -f orchestrator.yaml --agents agents
```

It keeps running, so ask for the latest reading from another terminal:

```bash
curl -sS http://127.0.0.1:8001/disk -H 'Content-Type: application/json' \
  --data '{"capability":"status","arguments":{}}'
```

```json
{"result":{"path":"/","free_percent":42.5,"low":false}}
```

Set `minFreePercent` to `100.0` in `orchestrator.yaml` and start it again: the
warning appears in the log and `low` becomes `true`, with no change to the Python.

See [Run from a YAML manifest](https://pyorchestrate.mintlify.app/cli/configuration#run-from-a-yaml-manifest)
for every field and option.
