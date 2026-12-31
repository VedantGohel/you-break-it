import json
import sqlite3
from pathlib import Path

from shop.catalog import PRODUCTS

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS stock (sku TEXT PRIMARY KEY, count INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS orders (id TEXT PRIMARY KEY, data TEXT NOT NULL);
"""


class Store:
    def __init__(self, path: Path):
        self.db = sqlite3.connect(path)
        # Shop data is temporary, so skip waiting for the disk on every save.
        self.db.execute("PRAGMA synchronous = OFF")
        self.db.execute("PRAGMA journal_mode = MEMORY")
        self.db.executescript(SCHEMA)
        self.db.executemany(
            "INSERT OR IGNORE INTO stock VALUES (?, ?)",
            [(product.sku, product.opening_stock) for product in PRODUCTS.values()],
        )
        self.db.commit()

    def load_session(self, session_id: str) -> dict:
        row = self.db.execute("SELECT data FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            return {"cart": {}, "coupon": None, "email": None, "last_seen": None}
        return json.loads(row[0])

    def save_session(self, session_id: str, session: dict) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO sessions VALUES (?, ?)", (session_id, json.dumps(session))
        )
        self.db.commit()

    def stock_count(self, sku: str) -> int:
        return self.db.execute("SELECT count FROM stock WHERE sku = ?", (sku,)).fetchone()[0]

    def change_stock(self, sku: str, change: int) -> None:
        self.db.execute("UPDATE stock SET count = count + ? WHERE sku = ?", (change, sku))
        self.db.commit()

    def next_order_number(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] + 1

    def save_order(self, order: dict) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO orders VALUES (?, ?)", (order["id"], json.dumps(order))
        )
        self.db.commit()

    def load_order(self, order_id: str) -> dict | None:
        row = self.db.execute("SELECT data FROM orders WHERE id = ?", (order_id,)).fetchone()
        return json.loads(row[0]) if row else None
