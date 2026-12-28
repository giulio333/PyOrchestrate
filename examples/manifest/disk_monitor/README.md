# YAML manifest

An agent checks the free space of a disk every few seconds, logs a warning when
it is low, and answers over HTTP with the latest reading. Two Deployments run it,
one for `/` and one for `/tmp`.

- `agents.py` says **how** the check works.
- `orchestrator.yaml` says **which** disks, how often, and the warning threshold.

In `orchestrator.yaml`, `config` holds the settings of one Deployment, and
`configRefs` takes from a ConfigMap the ones that are shared.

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
curl -sS http://127.0.0.1:8001/disk/system -H 'Content-Type: application/json' \
  --data '{"capability":"status","arguments":{}}'
```

```json
{"result":{"path":"/","free_percent":42.5,"low":false}}
```

Use `/disk/temp` for the other disk.

`min_free_percent` is the warning threshold, written once and used by both
Deployments. Change it to `100.0` and apply the file from another terminal, without
stopping anything:

```bash
uv run --extra manifest pyorchestrate apply -f orchestrator.yaml --wait 30
```

Both agents are replaced, every disk now counts as low, and `/disk/system` answers
`"low":true`. The Python stays the same. Add `--dry-run` to see the changes first.

You can make the same changes in a browser. Start the web interface, then open
<http://127.0.0.1:8000/manifest>:

```bash
uv run --extra manifest --extra web pyorchestrate-web --allow-control
```

The `commands` section opens the port the CLI connects to, and `allow: development`
lets it make changes. List the agents, add a replica and stop everything:

```bash
uv run pyorchestrate ps
uv run pyorchestrate scale system-disk 2
uv run pyorchestrate shutdown
```

See [Run from a YAML manifest](https://pyorchestrate.mintlify.app/cli/configuration#run-from-a-yaml-manifest)
for every field and option.
