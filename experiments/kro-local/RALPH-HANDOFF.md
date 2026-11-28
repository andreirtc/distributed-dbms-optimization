# Ralph’s DBMS handoff

Chromebook (Ralph) owns the storefront, synthetic data and load-test preparation under [issue #6](https://github.com/andreirtc/distributed-dbms-optimization/issues/6). Menard owns integration and hosting. The files here are a local pickup prototype and a candidate for Gate 1 review.

## What the team needs before the next gate

| Issue | Evidence to ask for now | Schedule later |
| --- | --- | --- |
| [#1 JC](https://github.com/andreirtc/distributed-dbms-optimization/issues/1) | Tool inventory, confirmed review owner, proposed benchmark queries and metrics, and a shared contract review checklist. Confirm the formal lead with the team. | Run the baseline and build the evidence dashboard at Gate 3. Add node and lag metrics at Gate 4. |
| [#2 Menard](https://github.com/andreirtc/distributed-dbms-optimization/issues/2) | FastAPI/Windows setup evidence and a published API proposal. Clarify whether `/health` checks the API process or the database. This prototype’s `/api/v1/health` checks PostgreSQL readiness. | Host the same storefront and run browse/search and checkout on the approved PostgreSQL contract at Gate 2. Review a framework migration separately if the team still wants one. |
| [#3 Michell](https://github.com/andreirtc/distributed-dbms-optimization/issues/3) | PostgreSQL 18 version output, ERD and keys, field mapping and constraints, migration/rollback proposal, and a small sample. Review with the whole team. | Deploy approved migrations to the primary at Gate 2. Plan subscriber schema rollout for Gate 4. |
| [#4 Rei](https://github.com/andreirtc/distributed-dbms-optimization/issues/4) | A backup and restore on a tiny local test database with restored counts and sample values. | Build Replica B at Gate 4. Rehearse recovery at Gate 5. Define manual promotion/recovery steps before claiming failover. |
| [#5 Diane](https://github.com/andreirtc/distributed-dbms-optimization/issues/5) | Tool inventory, LAN and TCP checklist, proposed read/write endpoints, replica routing and test plan. Mark untested Wi-Fi/router assumptions. | Configure approved LAN and HAProxy at Gate 4. Verify distribution across new connections and test pooling lag effects. |
| [#6 Ralph](https://github.com/andreirtc/distributed-dbms-optimization/issues/6) | Current asset/source handoff, tiny reproducible fixture, proposed mapping, integrity output, and prototype smoke instructions. Attach evidence to each completed checkbox. | Coordinate the approved workload with JC. Dry-run larger imports on an approved storage-rich node and retain measurement results at Gate 3. |

Ask each teammate for a PR or file link, exact command or test, expected and observed output, and any blocker. For the November 28 issue review, GitHub showed six open issues with no comments, the main branch, and one merged docs PR. That is evidence of what was visible on GitHub. A teammate may have additional local work.

The team can start PostgreSQL setup and the contract proposal while Ralph wraps the customer journey. Gate 1 is the reviewed ERD, field mapping, API contract, migration plan and small seed. Gate 2 is one useful end-to-end path: browse or search real products, customize, select branch and pickup time, save order plus stock changes, and retrieve a receipt. The database is part of that working website. Account features, 120 products, large benchmarks and LAN replication can follow.

## Source and data mapping for review

Treat this map as evidence of the local implementation. Review changes to shared names, types, and endpoints together.

| Input or event | Prototype destination | Integrity rule |
| --- | --- | --- |
| `catalog.json` product ID, name, category, list order, price and display details | `products` slug, name, category, position, integer `price_cents` and `presentation` JSONB | Unique slug and position. Multiply the fixture’s peso amounts by 100. |
| Menu option groups and numbered choices | `option_groups`, `option_choices`, `product_option_groups` | Each choice belongs to a real group. Each product/group pair appears once. Checkout validates requested choice numbers, multi-select and hot drink rules. |
| Seeded branch and starting product availability | `branches`, `branch_stock` | The branch/product pair identifies a stock row. Quantities stay nonnegative. |
| Checkout UUID, canonical request hash, branch and pickup time | `pickup_orders` | One order per UUID. An identical retry returns its receipt. An order’s pickup time cannot precede its creation time. |
| Ordered product, quantity and price at purchase | `order_items` | Link lines to an order and product. Save the purchased name and unit price so later menu edits preserve receipts. |
| Selected group, choice number, label and surcharge at purchase | `order_item_options` | Link to the order line and an allowed choice. Save the display label and price at purchase. |
| Accounts, payment events, loyalty, recipe inventory, historical order times | Pending shared design | Confirm the required fields and history rules before generating or loading records for these features. Pay at pickup applies to the prototype. |

PostgreSQL enforces the declared primary keys, foreign keys and checks in `migrations/001_initial.sql`. The read-only SQL audit checks receipt totals, missing lines, pickup timestamps, product-option compatibility, single-select cardinality and branch stock coverage. It uses saved receipt prices. Comparing old prices with the current catalog would flag valid history after menu edits.

## Run on Chromebook Linux

From the repository root, with the existing prototype virtual environment and local PostgreSQL configured per the [runbook](README.md):

```bash
python3 -B experiments/kro-local/prepare_storefront.py
cd experiments/kro-local
source .venv/bin/activate
python -B pickup_fixture.py --seed 20261128 --orders 8 > /tmp/kro-pickup-fixture.json
python -B -m unittest -v test_checkout
```

The fixture contains eight synthetic pickup payloads and their expected totals and choices. The same seed and catalog produce the same JSON. Posting those requests to a fresh prototype creates real test orders. PostgreSQL calculates pickup and creation times when the requests arrive. The generator leaves the database untouched.

Start the local prototype as described in the runbook and visit `http://127.0.0.1:8000/`. Search for `croissant`, pick Butter Croissant, choose a pickup time, and continue to the receipt. Use the separate local test database when running the submission checker. It consumes stock.

```bash
python -B verify_db.py
python -B verify_db.py --fixture --seed 20261128 --orders 8
psql -h 127.0.0.1 -p 55432 -U kro_local -d kro_local -f verify_pickup_integrity.sql
```

Expect the checker to report receipt, duplicate submission, stock decrement and rollback passing. The fixture run should report eight checked receipts and no extra stock use when those requests retry. Run without concurrent browser or test traffic while comparing stock. Each SQL audit count should be zero. Use the port and role for your local test instance.

## Locust and bulk loading

From the repo root, use Locust 2.47.0 in a virtual environment:

```bash
locust -f benchmarks/locust/pickup_smoke.py --host http://127.0.0.1:8000 \
  --headless -u 1 -r 1 -t 15s --csv /tmp/kro-pickup-smoke
```

This read-only run checks successful readiness and nonempty catalog JSON. Expect requests for both paths and zero failures against the seeded prototype. It is a smoke test for an experimental endpoint. Run it against the shared API after contract approval. Confirm the final paths, request mix, users, run length and CSV evidence with JC. A browser text search currently filters the catalog it already fetched. Locust measures the HTTP catalog request and cannot measure the browser filter directly.

After approval, build the loader around streaming deterministic batches and `COPY` on a storage-rich node. Pin the seed and generator revision, document row counts and expected relationships, write parents before children, and record a batch as complete only after its transaction commits. Compare counts, checks and integrity output before publishing results. Grow in steps and record time and disk or WAL use. Keep raw datasets and PostgreSQL data folders out of Git and off the Chromebook by default.

## Menard’s storefront handoff

- The branch contains the approved template, its individually packaged media, frontend script and stylesheet, catalog fixture, and build instructions. The generated `site/index.html` is rebuilt from the checkout. The original standalone export is a comparison input.
- Ralph can run `bash experiments/kro-local/run_local.sh` on Chromebook Linux. The launcher builds the approved export and uses a dedicated PostgreSQL cluster that retains orders and stock between runs. A browser pickup receipt and its branch stock count survived a full service restart. The Linux launcher is the reference for reproducing the flow before Menard’s Windows integration.
- The [Windows handoff steps](README.md#windows-handoff-to-menard) use the bundled input and the existing loopback API and database configuration. Menard still needs to verify those steps on Windows.
- Verify the 29-product baseline against the reviewed API before expanding to 120. Get an approved product list, category/group or option data and matched product visuals. Keep stable product IDs and ensure every item appears in search, opens its studio and returns the same displayed and server-calculated price.

## Local evidence on November 28, 2026

- Chromebook tools checked: Git 2.47.3, Python 3.13.5, Node 24.22.0 and PostgreSQL 17.12. The temporary test cluster used PostgreSQL 17.12. The shared deployment target remains PostgreSQL 18.
- The local build inputs and the local approved HTML export generated an offline storefront. The seeded API returned 29 products, three branches and three pickup slots. Desktop and 390 px browser runs searched the menu and placed pickup orders that returned ₱95 receipts. The browser reported no outside resource requests during those runs.
- Three checkout unit tests passed. The PostgreSQL smoke test passed receipt retrieval, concurrent duplicate submission, one stock decrement and rollback. The eight-order fixture passed twice, then extended to ten orders. All five integrity-audit counts were zero.
- Locust 2.47.0 ran against the Chromebook prototype on PostgreSQL 17.12 for 15 seconds with one user and a spawn rate of one user per second. Its final console showed 15 requests to `/api/v1/health` and 15 to `/api/v1/catalog`, with zero failures and exit code 0. This verifies the local smoke flow. Shared Windows integration, PostgreSQL 18 verification, and performance measurements are later team work.
- The bundled storefront build matched the browser HTML produced from the approved standalone export after trailing whitespace normalization.

## Defense practice

- **Why start the database before all 120 products exist?** A small sample covers keys, references, checkout transactions and prices. A bigger catalog alone does not prove the database path works.
- **What does the classroom smoke run prove?** The two HTTP endpoints answer and return expected JSON. Controlled repeated tests on realistic data are required for a performance claim.
- **Why use a fixed seed?** Teammates can regenerate the same input, compare counts and receipts, and repeat the same workload before and after a change.
- **Why store a receipt price?** The menu price can change later. The saved purchase price keeps the historical total correct.
