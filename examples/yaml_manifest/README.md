# YAML manifest

`agents.py` defines the agent, `orchestrator.yaml` decides how it runs.

Run these from this directory. Check the file:

```bash
uv run --extra manifest pyorchestrate validate -f orchestrator.yaml --agents agents
```

Start it, and stop it with Ctrl+C:

```bash
uv run --extra manifest --extra web pyorchestrate run -f orchestrator.yaml --agents agents
```

Call it from another terminal:

```bash
curl -sS http://127.0.0.1:8001/reports -H 'Content-Type: application/json' \
  --data '{"capability":"summarize","arguments":{"title":"Weekly report"}}'
```

The answer is `{"result":"Weekly report summarized"}`. Change `suffix` in
`orchestrator.yaml` and start it again to get another one.

See [Run from a YAML manifest](https://pyorchestrate.mintlify.app/cli/configuration#run-from-a-yaml-manifest)
for every field and option.
