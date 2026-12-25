# Fixtures

Answers of a real `pyorchestrate-web` over the orchestrator of
`e2e/engine.py`, each saved as `{ "status": …, "body": … }`. The unit tests
answer with them through `../fake.ts`.

To record one again after a payload changes, from the root of the repository:

```bash
uv run python frontend/e2e/engine.py 5599          # stops with Ctrl-D
uv run pyorchestrate-web --port 8099 --socket tcp://127.0.0.1:5599 --allow-control
curl -s -w '\n%{http_code}\n' http://127.0.0.1:8099/api/workloads
```

| File | Request, and how the server differs from the one above |
| --- | --- |
| `workloads`, `agents`, `console` | `GET /api/workloads`, `/api/agents`, `/api/console` |
| `stats` | `GET /api/orchestrator/stats` |
| `agent-classes`, `status` | `GET /api/agent-classes`, `/api/orchestrator/status`, with `--extra classes` after the port of `engine.py` |
| `connections` | `GET /api/connections`, with `--extra classes` |
| `logs` | `GET /api/logs` |
| `history` | `GET /api/history?last=1000000` |
| `history-next` | the same later, with `after_seq` of the last event of `history` |
| `error-unknown-agent`, `error-unknown-workload` | `GET /api/agents/ghost`, `/api/workloads/ghost` |
| `error-validation` | `GET /api/history?last=abc` |
| `error-control-disabled` | `POST /api/workloads/collector/scale` with `{"replicas": 1}`, without `--allow-control` |
| `error-no-token`, `error-wrong-token` | any request, with `--enable-auth --auth-token …` |
| `error-no-orchestrator` | any request, with nothing listening on `--socket` |

Keep no user name, host name or local path in them. `engine.py` sends no
heartbeats: the tests of heartbeats, gaps and limits build their events from a
recorded one.
