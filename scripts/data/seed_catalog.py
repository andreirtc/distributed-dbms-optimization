"""Idempotent Option B catalog seeder (`branches`, `products`, `branch_stock`).

Seeds either the 29 flagship items (`--catalog 29`) or the full 120-product catalog
(`--catalog 120`, default) from `scripts/data/catalog_120.json` into the merged
Option B schema (`schema/models.py`, Revision 20261207_0001).

Safe to run on a fresh migrated database OR one already seeded with
`schema/fixtures/sample_pickup_seed.sql`: existing product slugs and branch stock
counts are preserved, and newly added products automatically avoid `products.position`
collisions.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse


DEFAULT_CATALOG_PATH = Path(__file__).resolve().parent / "catalog_120.json"
VALID_CATEGORIES = {"coffee", "matcha-series", "non-coffee", "frappes", "bakehouse"}


def ensure_safe_host(dsn: str | None, allow_remote: bool) -> None:
    """Enforce localhost-only connections during Gates 1-3 unless explicitly overridden."""
    if allow_remote:
        return
    host = None
    if dsn:
        if "://" in dsn:
            host = urlparse(dsn).hostname
        else:
            for part in dsn.split():
                if part.startswith("host="):
                    host = part.split("=", 1)[1].strip("'\"")
    else:
        host = os.environ.get("PGHOST", "127.0.0.1")
    allowed = {"localhost", "127.0.0.1", "::1", "", None}
    if host not in allowed and not str(host).startswith("/"):
        raise RuntimeError(
            f"Refusing remote host '{host}' without --allow-remote (Gates 1-3 localhost guardrail)."
        )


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

    dsn = args.dsn or os.environ.get("DATABASE_URL") or os.environ.get("MIGRATION_DATABASE_URL")
    ensure_safe_host(dsn, args.allow_remote)

    with psycopg.connect(dsn) as conn:
        with conn.transaction():
            with conn.cursor() as cur:
                existing_rows = cur.execute("SELECT product_slug, position FROM products").fetchall()
                existing_slugs = {r[0] for r in existing_rows}
                occupied_positions = {int(r[1]) for r in existing_rows}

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
