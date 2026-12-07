# Storefront API contract proposal

**Gate 1 draft for team review.** Release 1 covers catalog browsing, pickup checkout, guest receipts, local registration and login/logout, and signed-in order history. Favorites, rewards, reorder, and promotions are deferred. This draft follows Michell’s seven-table Option B proposal at `0fb2bf0`, with guest receipt access still open for review. Ralph’s prototype is the storefront reference. The separate Gate 0 setup implements `GET /health`. [Team decision #15](https://github.com/andreirtc/distributed-dbms-optimization/issues/15) · [Option B data mapping](https://github.com/andreirtc/distributed-dbms-optimization/blob/0fb2bf015cb6514a62e68af7c7152792bb54d9c0/site-docs/data-mapping.md) · [Gate 0 setup branch](https://github.com/andreirtc/distributed-dbms-optimization/tree/feat/menard-gate-0-setup)

| Request | Successful response |
| --- | --- |
| `GET /health` | `200` and `{"status":"ok"}`. FastAPI process liveness, with no database access. |
| `GET /api/v1/health` | `200` and `{"status":"ok"}` after PostgreSQL answers `SELECT 1`. An unreachable configured database returns `503`. |
| `GET /api/v1/catalog` | `200` with `products`, `branches`, and `pickup_slots`. The storefront searches and filters the full catalog in the browser. Branch stock is checked at checkout. |
| `POST /api/v1/auth/register` | `201` with the public account fields. The customer signs in separately. |
| `POST /api/v1/auth/login` | `200` with the public account fields and a local session cookie. |
| `POST /api/v1/auth/logout` | `204` after revoking the current session and clearing its cookie. |
| `GET /api/v1/me/orders` | `200` with `{"orders":[...],"next_cursor":null}` or a cursor for the next page. Requires a signed-in user. |
| `POST /api/v1/orders` | `200` with the saved receipt for a new order or identical retry. |
| `GET /api/v1/orders/{order_id}` | `200` with the same receipt shape for the owner or an authorized guest. Returns `404` for an unknown valid UUID or insufficient access. |

## Local accounts and order history

- Registration accepts `{email, full_name, password}` and returns `{user_id, email, full_name}`. Normalize the email before uniqueness checks. Use a salted Argon2id password hash and keep passwords and hashes out of responses and logs. Duplicate email returns `409`. Invalid fields return `422`. [OWASP password storage guidance](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html)
- Login accepts `{email, password}` and returns the same public account fields. Invalid credentials return one generic `401` response. Rate-limit authentication attempts. On success, issue a fresh random 32-byte cookie token. Store its SHA-256 hex digest in `user_sessions.token_hash` with `user_id` and `expires_at`. Keep the raw token in the cookie. Resolve the user only from an unexpired matching session. Logout deletes the matching session row and clears the cookie, returning `204` even if the session has already ended.
- Set the session cookie with `HttpOnly`, `SameSite=Lax`, and `Path=/`. Use `Secure` over HTTPS, with a loopback-only HTTP exception for local development. Verify the configured storefront origin for browser requests that change state. Keep authentication and receipt responses out of shared caches with `Cache-Control: no-store`. [OWASP session guidance](https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html) · [OWASP CSRF guidance](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html)
- Derive `user_id` from the session and use a bound filter `WHERE user_id = :current_user_id` for order history. Return saved receipts newest first, ordered by `created_at DESC, order_id DESC`. Proposed pagination uses an opaque `cursor` and a `limit` from 1 to 50, defaulting to 20. Apply the owner filter on every page. An empty history returns `orders: []`. Missing or expired sessions return `401`.

## Catalog, pickup, and receipt

- Catalog products include `id` (the database’s `product_slug`), `name`, text `category`, `price_cents`, storefront presentation fields, and per-product `options` from `products.options_json`. Options are keyed by group code. Each group has `{label, multi, values}`, and each entry in `values` is a `[label, surcharge_cents]` pair. For Butter Croissant, `serving` lists `["As served", 0]` and `["Warmed", 0]` in that order. Products without options return an empty object.
- Checkout uses the submitted product ID, quantity, and zero-based choice indices. FastAPI checks the choices against `products.options_json` and computes prices from the database base prices and permitted surcharges. It stores the chosen labels in `order_items.selected_options` as JSONB. A single selection stores a string and a multi-selection stores an array of strings. Each line retains its purchased product name and unit price.
- Branches use `{code, name}`. Pickup slots use `{code, label, short_label}` with codes `asap`, `30m`, and `60m`. For a new order, derive both `created_at` and `pickup_at` from the same PostgreSQL transaction timestamp. Add 0, 30, or 60 minutes for the selected slot. For `asap`, the two timestamps are equal, satisfying the proposed `pickup_at >= created_at` constraint. Identical retries return the saved pickup time. [Schema review](https://github.com/andreirtc/distributed-dbms-optimization/pull/11)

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
     "unit_price_cents": 9500, "selected_options": {"serving": "Warmed"}}
  ]
}
```

Prices are integer centavos. The browser may display an estimate, but the API accepts no client-supplied prices or total. Receipts retain the purchase prices and selected option details even if the menu changes.

For Gate 2, receipt lookups use the single PostgreSQL primary. If replicas are introduced in Gate 4, keep immediate post-checkout lookups on the primary. The storefront can also display the receipt returned by `POST` immediately. Review any later replica routing against replication lag before enabling it. [Benchmark and review plan](https://github.com/andreirtc/distributed-dbms-optimization/pull/14)

## Buyer identity and receipt access

- For signed-in checkout, set `pickup_orders.user_id` from the session. For checkout with no session cookie, set it to `NULL`. Reject an expired or invalid cookie on checkout with `401` so an intended account order does not become a guest order. The server never accepts a buyer ID in the request body.
- For an account receipt, require a valid session whose user ID matches the saved `pickup_orders.user_id`. Apply the same check before returning a receipt on checkout retry.
- **Open proposal for guest receipts:** Generate a separate base64url token from 32 random bytes before checkout. Send it in `X-Guest-Receipt-Token` on guest checkout, retry, and receipt retrieval. Propose a nullable `pickup_orders.guest_receipt_token_hash` field for its SHA-256 hex digest. PR #11 does not contain this field. If approved, require the digest for new guest checkouts, compare it in constant time, and keep the raw token out of URLs and logs. Account orders and existing synthetic fixtures can leave the field empty. A guest order without a digest cannot be retrieved by UUID. Store the digest separately from `request_hash` so receipt authorization stays independent of retry validation.
- Return `404` for a missing order, the wrong account, or a missing or incorrect guest token on receipt lookup. Guest orders never appear in account history. The guest token authorizes access only to its guest receipt.

## Validation, conflicts, and retries

- `422` covers invalid UUIDs, payloads, branch codes, products, and choices. Accept 1–25 lines and strict integer quantities of 1–12 per line. Single-select groups use one integer choice index. Multi-select groups use arrays of distinct integer indices. Reject indices outside the catalog group and apply per-product rules, such as omitting ice for hot drinks. Reject unexpected fields, including buyer identity, price, and order total.
- `409` covers insufficient stock or an order UUID reused with a different payload by the authorized buyer. For a UUID tied to a different buyer or guest token, return a generic `404` without receipt details. Correct the cart or branch before sending a changed order with a new UUID.
- After a timeout or transient `503`, retry with the same UUID, unchanged payload, and the same buyer identity or guest token. Save a SHA-256 hex digest of the canonical request JSON in `pickup_orders.request_hash`, excluding `order_id`. Authorize the buyer and check for a completed matching request before repricing or debiting stock. The order, receipt lines, and stock debit commit together, so an identical retry returns the saved receipt even if the menu has changed.

## Review before implementation

- JC reviews paths, status codes, and retry cases for load tests.
- Michell reviews the UUID, stock transaction, and receipt fields against the ERD.
- Ralph confirms that the storefront can send choice indices and read the saved labels. Keep published option arrays in the same order so an index keeps its meaning. Review a versioned catalog or stable choice codes before reordering or removing a choice.
- Michell and Ralph confirm the guest token header, how the storefront retains it across retries, and whether to add `guest_receipt_token_hash` to `pickup_orders` or agree on another mechanism.
- **Open configuration decision:** Menard’s setup notes propose a dedicated `MIGRATION_DATABASE_URL`. Michell’s Alembic proposal reads `DATABASE_URL` or PostgreSQL `PG*` variables. Agree on the variable names and how to keep the app role separate from the schema migration role before running shared migrations. [Alembic proposal](https://github.com/andreirtc/distributed-dbms-optimization/pull/11)
- Before sign-off, review these acceptance cases: invalid login returns `401`, logout invalidates the session, account history excludes another user’s and all guest orders, a different account cannot retrieve a protected receipt, a guest with the correct token can retrieve their receipt, a client total is rejected, and an identical retry debits stock once.
- The team confirms the proposed receipt access, error codes, and retry limits. The lead records approval before shared routes or migrations are implemented.
