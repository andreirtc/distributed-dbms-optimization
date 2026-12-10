"""Idempotent Option B catalog seeder (`branches`, `products`, `branch_stock`).

Seeds either the 29 flagship items (`--catalog 29`) or the full 120-product catalog
(`--catalog 120`, default) from `scripts/data/catalog_120.json` into the merged
Option B schema (`schema/models.py`, Revision 20261207_0001).

Safe to run on a fresh migrated database OR one already seeded with
`schema/fixtures/sample_pickup_seed.sql`:
  - Accepts `PG*` env vars, standard `postgresql://`, or SQLAlchemy `postgresql+psycopg://` URLs
  - Verifies loopback target via `inet_server_addr()` and ALWAYS refuses read-only / replica targets
  - Acquires `LOCK TABLE products IN SHARE ROW EXCLUSIVE MODE` before assigning new positions
  - Preserves existing product slugs & branch stock counts, warning if an existing row differs
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
from pathlib import Path
from typing import Any


DEFAULT_CATALOG_PATH = Path(__file__).resolve().parent / "catalog_120.json"
VALID_CATEGORIES = {"coffee", "matcha-series", "non-coffee", "frappes", "bakehouse"}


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


def find_existing_drift(
    existing_by_slug: dict[str, tuple[str, str, int]],
    fixture_products: list[dict[str, Any]],
) -> list[str]:
    """Return human-readable warnings when a preserved DB product differs from the fixture."""
    warnings: list[str] = []
    for item in fixture_products:
        slug = item["product_slug"]
        if slug not in existing_by_slug:
            continue
        db_name, db_cat, db_price = existing_by_slug[slug]
        diffs: list[str] = []
        if db_name != item["name"]:
            diffs.append(f"name DB={db_name!r} vs fixture={item['name']!r}")
        if db_cat != item["category"]:
            diffs.append(f"category DB={db_cat!r} vs fixture={item['category']!r}")
        if int(db_price) != int(item["price_cents"]):
            diffs.append(f"price_cents DB={db_price} vs fixture={item['price_cents']}")
        if diffs:
            warnings.append(f"Preserved existing product '{slug}' differs from fixture: {', '.join(diffs)}")
    return warnings


def load_catalog_rows(
    catalog_path: Path = DEFAULT_CATALOG_PATH,
    mode: str = "120",
    existing_slugs: set[str] | None = None,
    occupied_positions: set[int] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate and expand catalog JSON into Option B `(branches, products)` rows.

    When `existing_slugs` / `occupied_positions` are provided (e.g. a DB that already
    ran `sample_pickup_seed.sql`), already-present slugs are skipped and new products
    get unique non-negative positions starting cleanly after occupied slots.
    """
    raw = json.loads(catalog_path.read_text(encoding="utf-8"))
    branches = raw["branches"]
    options_map = raw["options"]
    raw_products = raw["products"]

    if mode == "29":
        selected = [p for p in raw_products if not p.get("draft")]
        expected_count = 29
    elif mode == "120":
        selected = list(raw_products)
        expected_count = 120
    else:
        raise ValueError(f"Unsupported catalog mode: {mode}")

    if len(selected) != expected_count:
        raise ValueError(f"Expected {expected_count} products for mode={mode}, found {len(selected)}.")

    existing = existing_slugs or set()
    used_positions = set(occupied_positions or ())
    next_pos = 0

    rows: list[dict[str, Any]] = []
    seen_slugs: set[str] = set()
    for item in selected:
        slug = item["product_slug"]
        if slug in seen_slugs:
            raise ValueError(f"Duplicate product_slug in fixture: {slug}")
        seen_slugs.add(slug)

        category = item["category"]
        if category not in VALID_CATEGORIES:
            raise ValueError(f"Invalid category '{category}' for {slug}")
        price_cents = int(item["price_cents"])
        if price_cents <= 0:
            raise ValueError(f"Invalid price_cents for {slug}")

        options_json: dict[str, Any] = {}
        for group_code in item["groups"]:
            if group_code not in options_map:
                raise ValueError(f"Unknown option group '{group_code}' for {slug}")
            grp = options_map[group_code]
            options_json[group_code] = {
                "label": grp["label"],
                "multi": bool(grp.get("multi", False)),
                "values": [[lbl, int(cents)] for lbl, cents in grp["values"]],
            }

        if slug in existing:
            continue

        while next_pos in used_positions:
            next_pos += 1
        used_positions.add(next_pos)

        rows.append(
            {
                "product_slug": slug,
                "category": category,
                "position": next_pos,
                "name": item["name"],
                "price_cents": price_cents,
                "options_json": options_json,
                "presentation": dict(item.get("presentation") or {}),
            }
        )
        next_pos += 1

    return branches, rows


def seed_postgres(args: argparse.Namespace) -> None:
    import psycopg
    from psycopg.types.json import Jsonb

    dsn = normalize_dsn(
        args.dsn or os.environ.get("DATABASE_URL") or os.environ.get("MIGRATION_DATABASE_URL")
    )

    with psycopg.connect(dsn, autocommit=True) as conn:
        verify_live_connection(conn, args.allow_remote)

        with conn.transaction():
            with conn.cursor() as cur:
                # Serialize concurrent catalog inserts so assigned positions never race on UNIQUE (position).
                cur.execute("LOCK TABLE products IN SHARE ROW EXCLUSIVE MODE")

                existing_rows = cur.execute(
                    "SELECT product_slug, position, name, category, price_cents FROM products"
                ).fetchall()
                existing_slugs = {r[0] for r in existing_rows}
                occupied_positions = {int(r[1]) for r in existing_rows}
                existing_by_slug = {r[0]: (r[2], r[3], int(r[4])) for r in existing_rows}

                raw_fixture = json.loads(Path(args.catalog_file).read_text(encoding="utf-8"))
                selected_fixture = (
                    [p for p in raw_fixture["products"] if not p.get("draft")]
                    if args.catalog == "29"
                    else raw_fixture["products"]
                )
                for warning in find_existing_drift(existing_by_slug, selected_fixture):
                    print(f"WARNING: {warning}")

                branches, new_products = load_catalog_rows(
                    Path(args.catalog_file),
                    mode=args.catalog,
                    existing_slugs=existing_slugs,
                    occupied_positions=occupied_positions,
                )

                for b in branches:
                    cur.execute(
                        """
                        INSERT INTO branches (branch_code, name, position)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (branch_code) DO NOTHING
                        """,
                        (b["branch_code"], b["name"], int(b["position"])),
                    )

                inserted_products = 0
                for p in new_products:
                    cur.execute(
                        """
                        INSERT INTO products (
                            product_slug, category, position, name, price_cents, options_json, presentation
                        )
                        VALUES (%s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (product_slug) DO NOTHING
                        """,
                        (
                            p["product_slug"],
                            p["category"],
                            p["position"],
                            p["name"],
                            p["price_cents"],
                            Jsonb(p["options_json"]),
                            Jsonb(p["presentation"]),
                        ),
                    )
                    inserted_products += cur.rowcount

                cur.execute(
                    """
                    INSERT INTO branch_stock (branch_code, product_slug, quantity)
                    SELECT b.branch_code, p.product_slug, %s
                    FROM branches AS b
                    CROSS JOIN products AS p
                    ON CONFLICT (branch_code, product_slug) DO NOTHING
                    """,
                    (args.initial_stock,),
                )
                inserted_stock = cur.rowcount

                total_branches = cur.execute("SELECT count(*) FROM branches").fetchone()[0]
                total_products = cur.execute("SELECT count(*) FROM products").fetchone()[0]
                total_stock = cur.execute("SELECT count(*) FROM branch_stock").fetchone()[0]

    print(
        f"Seeded Option B catalog (--catalog {args.catalog}): "
        f"products=+{inserted_products} (total {total_products}), "
        f"branch_stock=+{inserted_stock} (total {total_stock}), "
        f"branches={total_branches}. Existing stock preserved."
    )
    print("Next: run `psql -f schema/scripts/verify_integrity.sql` and expect 0 violations.")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Idempotent Option B seeder for 29 flagship or 120 full catalog products."
    )
    parser.add_argument("--catalog", choices=("29", "120"), default="120", help="Seed 29 flagship or 120 full items.")
    parser.add_argument("--catalog-file", default=str(DEFAULT_CATALOG_PATH), help="Path to catalog_120.json.")
    parser.add_argument("--initial-stock", type=int, default=30, help="Starting units per branch/product.")
    parser.add_argument("--dsn", default=None, help="PostgreSQL DSN (defaults to DATABASE_URL or PG* env vars).")
    parser.add_argument("--allow-remote", action="store_true", help="Allow non-localhost DB host (Gate 4+ only).")
    parser.add_argument("--dry-run", action="store_true", help="Validate fixture and print counts without DB.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.initial_stock < 0:
        raise ValueError("--initial-stock must be nonnegative.")

    if args.dry_run:
        branches, products = load_catalog_rows(Path(args.catalog_file), mode=args.catalog)
        by_cat: dict[str, int] = {}
        for p in products:
            by_cat[p["category"]] = by_cat.get(p["category"], 0) + 1
        print(
            f"Dry-run OK (--catalog {args.catalog}): branches={len(branches)}, "
            f"products={len(products)}, branch_stock={len(branches) * len(products)}, "
            f"categories={by_cat}."
        )
        return 0

    seed_postgres(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
