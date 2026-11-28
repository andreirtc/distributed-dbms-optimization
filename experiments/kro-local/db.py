import json
import os
from pathlib import Path
from stat import S_ISDIR

import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


ROOT = Path(__file__).resolve().parent
PICKUP_MINUTES = {"asap": 0, "30m": 30, "60m": 60}


def connect():
    dsn = os.environ.get("KRO_LOCAL_DATABASE_URL")
    if not dsn:
        raise RuntimeError("Set KRO_LOCAL_DATABASE_URL to the isolated kro_local database.")
    config = conninfo_to_dict(dsn)
    if config.get("dbname") != "kro_local" or "service" in config:
        raise RuntimeError("Use a direct connection to the isolated kro_local database.")
    host = config.get("host", "")
    address = config.get("hostaddr")
    if host == "127.0.0.1" and address in (None, "127.0.0.1"):
        hostaddr = "127.0.0.1"
    elif os.name == "posix" and host.startswith("/") and "," not in host and address in (None, ""):
        info = Path(host).stat()
        if not S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise RuntimeError("The PostgreSQL socket directory must be private and owned by this user.")
        hostaddr = ""
    else:
        raise RuntimeError("Use 127.0.0.1 or a private Unix socket for the local experiment.")
    return psycopg.connect(dsn, hostaddr=hostaddr, connect_timeout=4, row_factory=dict_row)


def load_menu(connection):
    products = {}
    options = {}
    for row in connection.execute("SELECT * FROM products ORDER BY position"):
        products[row["slug"]] = {
            **row["presentation"], "id": row["slug"], "name": row["name"], "category": row["category"],
            "price_cents": row["price_cents"], "groups": [],
        }
    for row in connection.execute("""
        SELECT product_slug, group_code FROM product_option_groups ORDER BY position
    """):
        products[row["product_slug"]]["groups"].append(row["group_code"])
    for row in connection.execute("""
        SELECT g.code, g.label, g.multiple, c.label AS choice, c.surcharge_cents
        FROM option_groups g JOIN option_choices c ON c.group_code = g.code
        ORDER BY g.code, c.choice_number
    """):
        options.setdefault(row["code"], {
            "label": row["label"], "multi": row["multiple"], "values": [],
        })["values"].append([row["choice"], row["surcharge_cents"]])
    return products, options


def branches(connection):
    return list(connection.execute("SELECT code, name FROM branches ORDER BY position"))


def initialize():
    fixture = json.loads((ROOT / "catalog.json").read_text(encoding="utf-8"))
    with connect() as connection:
        connection.execute((ROOT / "migrations/001_initial.sql").read_text())
        for code, group in fixture["options"].items():
            connection.execute(
                "INSERT INTO option_groups VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                (code, group["label"], group.get("multi", False)),
            )
            for index, (label, price) in enumerate(group["values"]):
                connection.execute(
                    "INSERT INTO option_choices VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                    (code, index, label, price * 100),
                )
        for index, product in enumerate(fixture["products"]):
            presentation = {k: v for k, v in product.items() if k not in {"id","category","name","price","groups"}}
            connection.execute("""
                INSERT INTO products VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
            """, (product["id"], product["category"], index, product["name"], product["price"] * 100, Jsonb(presentation)))
            for position, code in enumerate(product["groups"]):
                connection.execute("""
                    INSERT INTO product_option_groups VALUES (%s,%s,%s) ON CONFLICT DO NOTHING
                """, (product["id"], code, position))
        for index, (code, name) in enumerate([
            ("sta-mesa","Sta. Mesa"), ("valenzuela","Valenzuela"), ("quezon-city","Quezon City"),
        ]):
            connection.execute("INSERT INTO branches VALUES (%s,%s,%s) ON CONFLICT DO NOTHING", (code, name, index))
        connection.execute("""
            INSERT INTO branch_stock (branch_code, product_slug, quantity)
            SELECT branches.code, products.slug, 30 FROM branches CROSS JOIN products
            ON CONFLICT DO NOTHING
        """)
        count = connection.execute("SELECT count(*) AS total FROM products").fetchone()["total"]
    print(f"Initialized kro_local with {count} products. Existing stock was retained.")


if __name__ == "__main__":
    initialize()
