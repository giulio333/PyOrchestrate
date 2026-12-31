# Back office

The back office of a busy online shop: 15 Deployments and 8 Jobs, some of them in trouble.
It does nothing real. It is a scene to explore in the
[web console](https://pyorchestrate.mintlify.app/cli/web-interface), with a bit of everything
in it.

```text
back_office/
├── agents/
│   ├── services.py    # stock, fraud and notifications: the ones the others call
│   ├── workers.py     # go through a queue; one of them keeps failing
│   └── jobs.py        # the work that ends
└── starter.py         # what runs, with which configuration, and the HTTP gateway
```

Run it from this directory, and stop it with Ctrl+C:

```bash
uv run --extra web python starter.py
```

In another terminal start the console, and open <http://127.0.0.1:8000>:

```bash
uv run --extra web --extra manifest pyorchestrate-web --allow-control
```

## What to look for

| Look at | What happens |
|---|---|
| `geo-lookup` | Fails every 10 to 30 seconds and is started again each time |
| `orders-ingest` | Calls `fraud` and `stock`. When there are not enough pieces the order is put aside with `out_of_stock`, an [expected error](https://pyorchestrate.mintlify.app/learn/agents/expected-errors) |
| `audit-writer` | Calls a Service that only its configuration names, so its line on the Map comes with the first call |
| `email-dispatcher` | Takes `batch_size` from the ConfigMap `limits`. Nobody uses the ConfigMap `site` |
| `image-resizer` | Has 12 replicas |
| `thumbnail-warmer` | One of its 8 replicas waits a few seconds for a worker slot |
| `import-catalogue` | Fails, tries again and succeeds |
| `cleanup-temp-files` | Fails at its only attempt |
| `send-invoices` | Waits for `nightly-report`, then fails three times and gives up |
| `backfill-2025` | Goes on for 25 minutes and shows how far it is |

After a minute `orders-ingest` goes from 4 to 6 replicas, and `email-dispatcher` gets a new
revision, one replica at a time.

## Try it yourself

Run the Job that waits for you, and ask for more replicas than the worker slots left:

```bash
uv run pyorchestrate run-job sync-suppliers
uv run pyorchestrate scale image-resizer 20
```

Three Services answer over HTTP too:

```bash
curl -sS http://127.0.0.1:8001/fraud \
  -H 'Content-Type: application/json' \
  --data '{"capability":"score","arguments":{"amount":240}}'
```
