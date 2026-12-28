# Online shop

A shop that sells one product. Customers place orders at the checkout, the checkout
takes the pieces from the warehouse, and when the stock is over the orders are refused.

```text
online_shop/
├── agents/
│   ├── customer.py    # places the orders
│   ├── checkout.py    # sells: takes the pieces and prices them
│   ├── warehouse.py   # holds the stock, and the OutOfStock error
│   └── restock.py     # delivers new pieces
└── starter.py         # replicas, dependencies, Services and the Job
```

```text
customer ──place_order──> checkout ──take_stock──> warehouse <──add_stock── restock-warehouse
```

| Workload | Kind | Replicas | Depends on | What it does |
|---|---|---|---|---|
| `warehouse` | Service | 1 | | `take_stock` and `add_stock`. Opens with `initial_stock` pieces |
| `checkout` | Service | 2 | `warehouse` | `place_order`: takes the pieces, returns the amount to pay |
| `customer` | Deployment | 0 | `checkout` | Buys one to three pieces every two seconds |
| `restock-warehouse` | Job, manual | | `warehouse` | Adds 100 pieces when you run it |

Each workload starts when the one it depends on is ready, so no call is made too early: see
[Dependencies](https://pyorchestrate.mintlify.app/learn/orchestrator/dependencies).

Run it from this directory, and stop it with Ctrl+C:

```bash
uv run python starter.py
```

The shop opens with no customers. In another terminal, let them in:

```bash
uv run pyorchestrate scale customer 3
```

With three customers the warehouse is empty after about half a minute. From then on each order is a
`WARNING` of the customer with the code `out_of_stock`, an
[expected error](https://pyorchestrate.mintlify.app/learn/agents/expected-errors):
the warehouse raises it and `checkout` lets it through. An `ERROR` is a call that
really failed. Fill the warehouse again:

```bash
uv run pyorchestrate run-job restock-warehouse
```

`uv run --extra web pyorchestrate-web --allow-control` shows the same in the
[web console](https://pyorchestrate.mintlify.app/cli/web-interface): on its Map the lines
with an expected error are amber, and those with a failure red.
