# Storefront API contract proposal

**Gate 1 draft for JC, Michell, Ralph, and the project lead.** Based on Ralph’s pickup prototype at `564f979`. This branch implements only `GET /health`. [Prototype source](https://github.com/andreirtc/distributed-dbms-optimization/blob/564f979/experiments/kro-local/main.py)

| Request | Successful response |
| --- | --- |
| `GET /health` | `200` and `{"status":"ok"}`. FastAPI process liveness, with no database access. |
| `GET /api/v1/health` | `200` and `{"status":"ok"}` after PostgreSQL answers `SELECT 1`. An unreachable configured database returns `503`. |
| `GET /api/v1/catalog` | `200` with `products`, `options`, `branches`, and `pickup_slots`. No search parameters. The storefront filters the fetched catalog. |
| `POST /api/v1/orders` | `200` with the saved receipt for a new order or identical retry. |
| `GET /api/v1/orders/{order_id}` | `200` with the same receipt shape, or `404` for an unknown valid UUID. |

## Catalog, pickup, and receipt

- Products include `id`, `name`, numeric `category`, `price_cents`, option group codes in `groups`, and storefront presentation fields.
- `options` maps each group code to `{label, multi, values}`. Each value is a `[label, surcharge_cents]` pair identified by its zero-based array index.
- Branches use `{code, name}`. Pickup slots use `{code, label, short_label}` with codes `asap`, `30m`, and `60m`. The server calculates the pickup time.

Example pickup request:

```json
{
  "order_id": "bd195a54-3e9f-45d2-a3a9-47f2841ad04f",
  "branch": "sta-mesa",
  "slot": "30m",
  "items": [
    {"product_id": "croissant", "quantity": 1, "options": {"serving": 1}}
  ]
}
```

Example saved receipt:

```json
{
  "order_id": "bd195a54-3e9f-45d2-a3a9-47f2841ad04f",
  "branch": "Sta. Mesa",
  "pickup_at": "2026-12-07T08:30:00Z",
  "total_cents": 9500,
  "items": [
    {"product_id": "croissant", "name": "Butter Croissant", "quantity": 1,
     "unit_price_cents": 9500, "options": ["Warmed"]}
  ]
}
```

Prices are integer centavos. The server calculates totals from catalog prices and validated options. Receipts retain the purchase prices and option labels.

## Validation, conflicts, and retries

- `422` covers invalid UUIDs, payloads, branch codes, products, and choices. Accept 1–25 lines and strict integer quantities of 1–12 per line. Single-select choices use one integer. Multi-select choices use an array of distinct integers. Hot drinks omit the ice group. The prototype’s `detail` can be a validation list or a business-rule message string.
- `409` covers insufficient stock or reuse of a UUID for a different payload. Fix the cart or branch before sending a changed order with a new UUID.
- After a timeout or transient `503`, retry with the same UUID and unchanged payload. The prototype hashes the canonical payload, including array order, and returns the saved receipt on an identical retry. Order lines, stock debit, and receipt commit together. A replay does not debit stock again.

## Review before implementation

- JC reviews paths, status codes, and retry cases for load tests.
- Michell reviews the UUID, stock transaction, and receipt fields against the ERD.
- Ralph verifies which catalog fields the storefront needs and whether it can adopt explicit choice IDs.
- The team agrees on receipt access, error codes, and retry limits. The lead records approval before shared routes or migrations are implemented.
