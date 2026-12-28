# Online shop

Customers buy, four departments serve them by calling each other's capabilities,
and some orders are refused with the reason in the log.

```text
online_shop/
├── agents/
│   ├── services.py   # Inventory, Payments, Shipping, Orders
│   ├── errors.py     # OutOfStock, CardRefused, NoCourier
│   ├── customer.py   # places the orders
│   ├── jobs.py       # LoadWarehouse
│   └── log.py        # the log level of the agents
└── starter.py        # replicas, Services and Jobs
```

```text
customer ──> orders ──> inventory   (take the pieces)
                   ├──> payments    (charge the card)
                   └──> shipping    (send the parcel)
```

| Workload | Kind | Replicas | What it does |
|---|---|---|---|
| `orders` | Service | 3 | Calls the other three |
| `inventory` | Service | 1 | Holds the stock |
| `payments` | Service, processes | 2 | Refuses one card in ten |
| `shipping` | Service | 2 | Has no courier one time in twenty |
| `customer` | Deployment | 3 | One order every two seconds |
| `load-warehouse` | Job | | Adds 100 pieces |

Run it from this directory, and stop it with Ctrl+C:

```bash
uv run python starter.py
```

An order that is refused is a `WARNING` of the customer, with its code: `out_of_stock`,
`card_refused` or `no_courier`. These are
[expected errors](https://pyorchestrate.mintlify.app/learn/agents/expected-errors):
each department raises its own, and `orders` lets them through. An `ERROR` is a call
that really failed. The warehouse is empty after about half a minute. In another
terminal, fill it again:

```bash
uv run pyorchestrate run-job load-warehouse
```

`uv run --extra web pyorchestrate-web --allow-control` shows the same in the
[web console](https://pyorchestrate.mintlify.app/cli/web-interface): on its Map the lines
with an expected error are amber, and those with a failure red.
