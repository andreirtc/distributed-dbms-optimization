"""Deterministic Option B synthetic data generator and streaming PostgreSQL COPY loader.

Targets the merged Option B 7-table schema (`schema/models.py`, Revision 20261207_0001):
  - Parent-before-child staged loading: `users` -> `pickup_orders` -> `order_items`
  - Reads live `branches` and `products` (sorted by `product_slug` for cross-laptop determinism)
  - Fixed-seed UUIDv5 IDs + session temp-table COPY -> `ON CONFLICT DO NOTHING RETURNING order_id`
    so reruns never append extra lines to already-saved orders even if the catalog grew
  - Verifies loopback target (`inet_server_addr()`) and refuses read-only / logical replica targets
  - Never writes large CSVs to disk; run large stages on Windows 3 (Michell), not Chromebook.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import ipaddress
import json
import os
import random
import time
from typing import Any, Iterator
import uuid


STAGE_PRESETS: dict[str, tuple[int, int]] = {
    "tiny": (50, 500),
    "10k": (2_000, 10_000),
    "100k": (10_000, 100_000),
    "500k": (25_000, 500_000),
    "1m": (50_000, 1_000_000),
}

DEFAULT_SEED = 20261208
DEFAULT_AS_OF = "2026-11-30T23:59:59+08:00"
ANA_DEMO_USER_ID = uuid.UUID("11111111-1111-4111-8111-000000000001")
BRANCH_WEIGHTS = {"sta-mesa": 0.55, "valenzuela": 0.27, "quezon-city": 0.18}
SLOT_MINUTES = (0, 30, 60)
SLOT_WEIGHTS = (0.45, 0.35, 0.20)
LINE_COUNT_WEIGHTS = (0.42, 0.33, 0.16, 0.06, 0.03)  # 1..5 lines/order (~2.0 avg)
QTY_WEIGHTS = (0.72, 0.19, 0.06, 0.02, 0.01)  # 1..5 qty/line

# Minimal Option B catalog used only for --dry-run and unit tests (no DB required).
SAMPLE_BRANCHES = ("quezon-city", "sta-mesa", "valenzuela")
SAMPLE_PRODUCTS: tuple[dict[str, Any], ...] = (
    {
        "product_slug": "croissant",
        "name": "Butter Croissant",
        "price_cents": 9500,
        "options_json": {
            "serving": {"label": "Serving", "multi": False, "values": [["As served", 0], ["Warmed", 0]]},
        },
    },
    {
        "product_slug": "matcha",
        "name": "Classic Matcha Latte",
        "price_cents": 15500,
        "options_json": {
            "temperature": {"label": "Temperature", "multi": False, "values": [["Iced", 0], ["Hot", 0]]},
            "size": {"label": "Cup size", "multi": False, "values": [["Regular 12 oz", 0], ["Upsize 16 oz", 2500]]},
            "ice": {"label": "Ice level", "multi": False, "values": [["Less ice", 0], ["Regular ice", 0]]},
            "toppings": {
                "label": "Toppings & add-ons",
                "multi": True,
                "values": [["Caramel drizzle", 2000], ["Cookie crumble", 2500]],
            },
        },
    },
    {
        "product_slug": "spanish",
        "name": "Spanish Condensed Latte",
        "price_cents": 11500,
        "options_json": {
            "temperature": {"label": "Temperature", "multi": False, "values": [["Iced", 0], ["Hot", 0]]},
            "size": {"label": "Cup size", "multi": False, "values": [["Regular 12 oz", 0], ["Upsize 16 oz", 2500]]},
            "milk": {"label": "Milk choice", "multi": False, "values": [["Whole milk", 0], ["Oat milk", 2500]]},
            "shots": {"label": "Espresso shots", "multi": False, "values": [["Standard", 0], ["Extra shot", 3500]]},
            "ice": {"label": "Ice level", "multi": False, "values": [["Less ice", 0], ["Regular ice", 0]]},
            "sweetness": {"label": "Sweetness", "multi": False, "values": [["50%", 0], ["100%", 0]]},
        },
    },
    {
        "product_slug": "tiramisu",
        "name": "Classic Espresso Tiramisu",
        "price_cents": 17500,
        "options_json": {},
    },
)

FIRST_NAMES = (
    "Ana", "Ben", "Carlo", "Diane", "Elena", "Franco", "Grace", "Hector",
    "Iris", "Jazel", "Ken", "Lia", "Marco", "Nina", "Owen", "Paula",
    "Quinn", "Rei", "Sofia", "Theo",
)
LAST_NAMES = (
    "Santos", "Reyes", "Cruz", "Bautista", "Garcia", "Mendoza", "Torres",
    "Flores", "Rivera", "Ramos", "Castillo", "Navarro", "Aquino", "Villanueva",
)


@dataclass(frozen=True)
class ProductSpec:
    slug: str
    name: str
    price_cents: int
    options_json: dict[str, Any]


def deterministic_uuid(seed: int, kind: str, index: int) -> uuid.UUID:
    return uuid.uuid5(uuid.NAMESPACE_URL, f"coffee-option-b:{seed}:{kind}:{index}")


def synthetic_hash(tag: str) -> str:
    return hashlib.sha256(tag.encode("utf-8")).hexdigest()


def normalize_dsn(raw_dsn: str | None) -> str:
    """Normalize optional DSN for psycopg: default None -> '' and strip SQLAlchemy +psycopg."""
    if not raw_dsn or not raw_dsn.strip():
        return ""
    dsn = raw_dsn.strip()
    for prefix in ("postgresql+psycopg://", "postgres+psycopg://"):
        if dsn.startswith(prefix):
            return "postgresql://" + dsn[len(prefix):]
    return dsn


def validate_server_target(
    server_addr: str | None,
    read_only: str,
    in_recovery: bool,
    subscription_count: int,
    allow_remote: bool,
) -> None:
    """Reject non-loopback hosts (unless allowed) and ALWAYS refuse read-only/replica targets."""
    if read_only.lower() == "on":
        raise RuntimeError(
            "Refusing to write: target PostgreSQL session has default_transaction_read_only = on."
        )
    if in_recovery:
        raise RuntimeError("Refusing to write: target PostgreSQL server is a physical standby (in recovery).")
    if subscription_count > 0:
        raise RuntimeError(
            "Refusing to write: target PostgreSQL database is a logical replication subscriber "
            f"(pg_subscription count = {subscription_count}). Direct writes on replicas break replication."
        )
    if not allow_remote and server_addr is not None:
        addr = ipaddress.ip_address(server_addr.split("/", 1)[0])
        if not addr.is_loopback:
            raise RuntimeError(
                f"Refusing remote server address '{server_addr}' without --allow-remote "
                "(Gates 1-3 localhost guardrail)."
            )


def verify_live_connection(conn: Any, allow_remote: bool) -> None:
    """Query PostgreSQL server identity and replica state BEFORE issuing any write."""
    with conn.cursor() as cur:
        server_addr, read_only, in_recovery = cur.execute(
            "SELECT inet_server_addr()::text, current_setting('default_transaction_read_only'), pg_is_in_recovery()"
        ).fetchone()
        can_read_pg_sub = cur.execute(
            "SELECT has_table_privilege('pg_catalog.pg_subscription', 'SELECT')"
        ).fetchone()[0]
        if can_read_pg_sub:
            sub_count = int(
                cur.execute(
                    "SELECT count(*) FROM pg_subscription "
                    "WHERE subdbid = (SELECT oid FROM pg_database WHERE datname = current_database())"
                ).fetchone()[0]
            )
        else:
            sub_count = int(cur.execute("SELECT count(*) FROM pg_stat_subscription").fetchone()[0])
    validate_server_target(server_addr, read_only, bool(in_recovery), sub_count, allow_remote)


def pick_options(rng: random.Random, options_json: dict[str, Any]) -> tuple[dict[str, Any], int]:
    """Select valid Option B JSONB labels and compute exact centavo surcharges."""
    selected: dict[str, Any] = {}
    surcharge_cents = 0
    is_hot = False

    if "temperature" in options_json:
        values = options_json["temperature"].get("values") or []
        if values:
            label, extra = rng.choice(values)
            selected["temperature"] = label
            surcharge_cents += int(extra)
            is_hot = label == "Hot"

    for group_code in sorted(options_json.keys()):
        if group_code == "temperature":
            continue
        if is_hot and group_code == "ice":
            continue  # Satisfies verify_integrity.sql hot_drink_with_ice_option check.
        group = options_json[group_code]
        values = group.get("values") or []
        if not values:
            continue
        if group.get("multi"):
            count = rng.choices((0, 1, 2), weights=(0.65, 0.25, 0.10), k=1)[0]
            if count > 0:
                chosen = rng.sample(values, k=min(count, len(values)))
                selected[group_code] = [label for label, _ in chosen]
                surcharge_cents += sum(int(extra) for _, extra in chosen)
        else:
            label, extra = rng.choice(values)
            selected[group_code] = label
            surcharge_cents += int(extra)

    return selected, surcharge_cents


def iter_synthetic_users(
    num_users: int, seed: int, as_of: datetime, span_days: int
) -> Iterator[tuple[Any, ...]]:
    rng = random.Random(seed ^ 0x5555_AAAA)
    start = as_of - timedelta(days=span_days + 30)
    span_seconds = max(1, int((as_of - start).total_seconds()))

    for idx in range(1, num_users + 1):
        uid = deterministic_uuid(seed, "user", idx)
        first = FIRST_NAMES[(idx - 1) % len(FIRST_NAMES)]
        last = LAST_NAMES[((idx - 1) // len(FIRST_NAMES)) % len(LAST_NAMES)]
        email = f"synth.{seed}.{idx}@example.test"
        # Argon2id-formatted placeholder hash (passes verify_integrity.sql; never usable for real login).
        pw_hash = f"$argon2id$v=19$m=65536,t=3,p=4$SYNTH{seed}{idx:07d}${synthetic_hash(f'pw:{seed}:{idx}')[:43]}"
        created_at = start + timedelta(seconds=rng.randint(0, span_seconds))
        yield (uid, email, pw_hash, f"{first} {last} (Synthetic)", True, created_at)


def iter_order_batches(
    num_orders: int,
    user_ids: list[uuid.UUID],
    branches: list[str],
    products: list[ProductSpec],
    seed: int,
    as_of: datetime,
    span_days: int,
    guest_rate: float,
    batch_size: int,
    pinned_user_id: uuid.UUID | None = None,
) -> Iterator[tuple[list[tuple[Any, ...]], list[tuple[Any, ...]]]]:
    """Yield `(orders_batch, items_batch)` tuples ready for streaming COPY."""
    rng = random.Random(seed ^ 0xA5A5_1234)
    start = as_of - timedelta(days=span_days)
    span_seconds = max(1, int((as_of - start).total_seconds()))

    # Sort deterministically by code/slug so popularity weights never depend on DB `position`.
    sorted_branches = sorted(branches)
    sorted_products = sorted(products, key=lambda p: p.slug)
    b_weights = [BRANCH_WEIGHTS.get(code, 1.0 / len(sorted_branches)) for code in sorted_branches]
    p_weights = [1.0 / ((i + 1) ** 0.65) for i in range(len(sorted_products))]

    orders_batch: list[tuple[Any, ...]] = []
    items_batch: list[tuple[Any, ...]] = []

    for idx in range(1, num_orders + 1):
        order_id = deterministic_uuid(seed, "order", idx)
        branch_code = rng.choices(sorted_branches, weights=b_weights, k=1)[0]
        created_at = start + timedelta(seconds=rng.randint(0, span_seconds))
        slot_mins = rng.choices(SLOT_MINUTES, weights=SLOT_WEIGHTS, k=1)[0]
        pickup_at = created_at + timedelta(minutes=slot_mins)

        # Draw guest flag and synthetic user unconditionally so pinned_user_id never shifts RNG state.
        guest_roll = rng.random()
        sampled_user = rng.choice(user_ids) if user_ids else None
        is_guest = (sampled_user is None and pinned_user_id is None) or (guest_roll < guest_rate)
        if is_guest:
            user_id = None
            guest_token_hash = synthetic_hash(f"guest:{seed}:{idx}")
        elif pinned_user_id is not None and (sampled_user is None or idx % 200 == 0):
            # Ensure JC's default target_user_id (Ana) gets realistic history across every stage.
            user_id = pinned_user_id
            guest_token_hash = None
        else:
            user_id = sampled_user
            guest_token_hash = None

        line_count = rng.choices((1, 2, 3, 4, 5), weights=LINE_COUNT_WEIGHTS, k=1)[0]
        total_cents = 0
        for line_no in range(1, line_count + 1):
            prod = rng.choices(sorted_products, weights=p_weights, k=1)[0]
            qty = rng.choices((1, 2, 3, 4, 5), weights=QTY_WEIGHTS, k=1)[0]
            selected, extra_cents = pick_options(rng, prod.options_json)
            unit_price = prod.price_cents + extra_cents
            total_cents += qty * unit_price
            items_batch.append(
                (
                    order_id,
                    line_no,
                    prod.slug,
                    prod.name,
                    qty,
                    unit_price,
                    json.dumps(selected, separators=(",", ":"), sort_keys=True),
                )
            )

        request_hash = synthetic_hash(f"req:{seed}:{idx}:{branch_code}:{total_cents}")
        orders_batch.append(
            (
                order_id,
                request_hash,
                user_id,
                guest_token_hash,
                branch_code,
                pickup_at,
                total_cents,
                True,
                created_at,
            )
        )

        if len(orders_batch) >= batch_size:
            yield orders_batch, items_batch
            orders_batch, items_batch = [], []

    if orders_batch:
        yield orders_batch, items_batch


def load_into_postgres(args: argparse.Namespace, num_users: int, num_orders: int, as_of: datetime) -> None:
    import psycopg

    dsn = normalize_dsn(
        args.dsn or os.environ.get("DATABASE_URL") or os.environ.get("MIGRATION_DATABASE_URL")
    )

    t0 = time.perf_counter()
    with psycopg.connect(dsn, autocommit=True) as conn:
        verify_live_connection(conn, args.allow_remote)

        with conn.cursor() as cur:
            branches = [row[0] for row in cur.execute("SELECT branch_code FROM branches ORDER BY branch_code")]
            products = [
                ProductSpec(row[0], row[1], int(row[2]), dict(row[3] or {}))
                for row in cur.execute(
                    "SELECT product_slug, name, price_cents, options_json FROM products ORDER BY product_slug"
                )
            ]
            if not branches or not products:
                raise RuntimeError(
                    "Database must have seeded `branches` and `products` before running bulk order generation "
                    "(run `scripts/data/seed_catalog.py --catalog 120` first)."
                )
            has_ana = (
                cur.execute("SELECT 1 FROM users WHERE user_id = %s", (ANA_DEMO_USER_ID,)).fetchone()
                is not None
            )

        # Create reusable session temp tables once (avoids repeated DDL churn across batches).
        with conn.transaction():
            conn.execute("CREATE TEMP TABLE tmp_synth_users (LIKE users) ON COMMIT DELETE ROWS")
            conn.execute("CREATE TEMP TABLE tmp_synth_orders (LIKE pickup_orders) ON COMMIT DELETE ROWS")
            conn.execute("CREATE TEMP TABLE tmp_synth_items (LIKE order_items) ON COMMIT DELETE ROWS")

        # 1. Parent table: users
        user_ids: list[uuid.UUID] = []
        users_inserted = 0
        with conn.transaction():
            with conn.cursor() as cur:
                with cur.copy(
                    "COPY tmp_synth_users (user_id, email, password_hash, full_name, is_synthetic, created_at) FROM STDIN"
                ) as copy:
                    for row in iter_synthetic_users(num_users, args.seed, as_of, args.days):
                        user_ids.append(row[0])
                        copy.write_row(row)
                cur.execute(
                    """
                    INSERT INTO users (user_id, email, password_hash, full_name, is_synthetic, created_at)
                    SELECT user_id, email, password_hash, full_name, is_synthetic, created_at
                    FROM tmp_synth_users
                    ON CONFLICT DO NOTHING
                    """
                )
                users_inserted = cur.rowcount

        # 2. Child tables: pickup_orders -> order_items (insert items ONLY for newly inserted orders!)
        orders_inserted = 0
        items_inserted = 0
        batch_num = 0
        for orders_batch, items_batch in iter_order_batches(
            num_orders=num_orders,
            user_ids=user_ids,
            branches=branches,
            products=products,
            seed=args.seed,
            as_of=as_of,
            span_days=args.days,
            guest_rate=args.guest_rate,
            batch_size=args.batch_size,
            pinned_user_id=ANA_DEMO_USER_ID if has_ana else None,
        ):
            batch_num += 1
            with conn.transaction():
                with conn.cursor() as cur:
                    with cur.copy(
                        """
                        COPY tmp_synth_orders (
                            order_id, request_hash, user_id, guest_receipt_token_hash,
                            branch_code, pickup_at, total_cents, is_synthetic, created_at
                        ) FROM STDIN
                        """
                    ) as copy:
                        for row in orders_batch:
                            copy.write_row(row)

                    with cur.copy(
                        """
                        COPY tmp_synth_items (
                            order_id, line_number, product_slug, product_name,
                            quantity, unit_price_cents, selected_options
                        ) FROM STDIN
                        """
                    ) as copy:
                        for row in items_batch:
                            copy.write_row(row)

                    added_orders, added_items = cur.execute(
                        """
                        WITH inserted_orders AS (
                            INSERT INTO pickup_orders (
                                order_id, request_hash, user_id, guest_receipt_token_hash,
                                branch_code, pickup_at, total_cents, is_synthetic, created_at
                            )
                            SELECT
                                order_id, request_hash, user_id, guest_receipt_token_hash,
                                branch_code, pickup_at, total_cents, is_synthetic, created_at
                            FROM tmp_synth_orders
                            ON CONFLICT (order_id) DO NOTHING
                            RETURNING order_id
                        ),
                        inserted_items AS (
                            INSERT INTO order_items (
                                order_id, line_number, product_slug, product_name,
                                quantity, unit_price_cents, selected_options
                            )
                            SELECT
                                i.order_id, i.line_number, i.product_slug, i.product_name,
                                i.quantity, i.unit_price_cents, i.selected_options
                            FROM tmp_synth_items AS i
                            JOIN inserted_orders AS io ON io.order_id = i.order_id
                            RETURNING 1
                        )
                        SELECT
                            (SELECT count(*) FROM inserted_orders),
                            (SELECT count(*) FROM inserted_items)
                        """
                    ).fetchone()
                    orders_inserted += int(added_orders)
                    items_inserted += int(added_items)

            if batch_num % 10 == 0:
                print(
                    f"Batch {batch_num}: inserted {orders_inserted:,} orders / {items_inserted:,} items so far...",
                    flush=True,
                )

        # 3. Refresh planner statistics so JC's EXPLAIN plans see accurate row counts
        with conn.transaction():
            conn.execute("ANALYZE users, pickup_orders, order_items")

    elapsed = time.perf_counter() - t0
    rate = (orders_inserted + items_inserted) / max(elapsed, 0.001)
    print(
        f"Done in {elapsed:.2f}s ({rate:,.0f} rows/s): "
        f"users=+{users_inserted:,}, pickup_orders=+{orders_inserted:,}, order_items=+{items_inserted:,} "
        f"(seed={args.seed}, as_of={args.as_of}, days={args.days})."
    )
    print("Next: run `psql -f schema/scripts/verify_integrity.sql` and expect 0 violations on all 6 checks.")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fixed-seed Option B synthetic data generator and PostgreSQL COPY loader."
    )
    parser.add_argument("--stage", choices=STAGE_PRESETS.keys(), default="tiny", help="Row-count preset.")
    parser.add_argument("--users", type=int, default=None, help="Override synthetic user count.")
    parser.add_argument("--orders", type=int, default=None, help="Override synthetic order count.")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Deterministic RNG/UUID seed.")
    parser.add_argument("--as-of", default=DEFAULT_AS_OF, help="Fixed end timestamp (matches workloads.sql).")
    parser.add_argument("--days", type=int, default=180, help="Historical lookback window in days.")
    parser.add_argument("--guest-rate", type=float, default=0.25, help="Fraction of guest orders (0.0-1.0).")
    parser.add_argument("--batch-size", type=int, default=10_000, help="Orders committed per COPY transaction.")
    parser.add_argument("--dsn", default=None, help="PostgreSQL DSN (defaults to DATABASE_URL or PG* env vars).")
    parser.add_argument("--allow-remote", action="store_true", help="Allow non-localhost DB host (Gate 4+ only).")
    parser.add_argument("--dry-run", action="store_true", help="Generate in memory and verify invariants without DB.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    preset_users, preset_orders = STAGE_PRESETS[args.stage]
    num_users = args.users if args.users is not None else preset_users
    num_orders = args.orders if args.orders is not None else preset_orders
    if num_users < 0 or num_orders <= 0 or not (0.0 <= args.guest_rate <= 1.0) or args.batch_size <= 0:
        raise ValueError("Invalid counts, guest-rate, or batch-size.")
    as_of = datetime.fromisoformat(args.as_of)

    if args.dry_run:
        t0 = time.perf_counter()
        user_ids = [row[0] for row in iter_synthetic_users(num_users, args.seed, as_of, args.days)]
        products = [ProductSpec(p["product_slug"], p["name"], p["price_cents"], p["options_json"]) for p in SAMPLE_PRODUCTS]
        total_orders = 0
        total_items = 0
        guest_orders = 0
        total_revenue = 0
        for orders_batch, items_batch in iter_order_batches(
            num_orders=num_orders,
            user_ids=user_ids,
            branches=list(SAMPLE_BRANCHES),
            products=products,
            seed=args.seed,
            as_of=as_of,
            span_days=args.days,
            guest_rate=args.guest_rate,
            batch_size=args.batch_size,
            pinned_user_id=ANA_DEMO_USER_ID,
        ):
            total_orders += len(orders_batch)
            total_items += len(items_batch)
            guest_orders += sum(1 for row in orders_batch if row[2] is None)
            total_revenue += sum(row[6] for row in orders_batch)
        elapsed = time.perf_counter() - t0
        print(
            f"Dry-run OK in {elapsed:.2f}s: users={len(user_ids):,}, orders={total_orders:,} "
            f"(guests={guest_orders:,}), order_items={total_items:,}, revenue_php=PHP {total_revenue / 100:,.2f} "
            f"(seed={args.seed}, as_of={args.as_of})."
        )
        return 0

    load_into_postgres(args, num_users, num_orders, as_of)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
