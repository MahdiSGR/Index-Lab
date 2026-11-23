import time, csv, statistics
import mysql.connector  # type: ignore[import-not-found]
import pandas as pd  # type: ignore[import-not-found]
import os
from dotenv import load_dotenv

load_dotenv()

SIZES = [10_000, 100_000, 1_000_000]
RUNS = 6                    # اجرای اول دور ریخته می‌شود، ۵ تای بعدی میانگین می‌شود
DATA_DIR = "/home/mahdi-sgr/Codes/Python/Index_Lab/results"

MODES = {
    "none": [],
    "single": [
        "CREATE INDEX idx_customer ON orders (customer_id)",
        "CREATE INDEX idx_status ON orders (status)",
        "CREATE INDEX idx_created ON orders (created_at)",
    ],
    "composite": [
        "CREATE INDEX idx_comp ON orders (customer_id, status, created_at)",
    ],
}

QUERIES = {
    "q1_equality": "SELECT * FROM orders WHERE status = 'paid'",
    "q2_range": "SELECT * FROM orders WHERE created_at BETWEEN '2024-01-01' AND '2024-01-31'",
    "q3_two_cols": "SELECT * FROM orders WHERE customer_id = 500 AND status = 'paid'",
    "q4_order_by": "SELECT * FROM orders WHERE customer_id = 500 ORDER BY created_at",
}

conn = mysql.connector.connect(
    host=os.getenv("DB_HOST", "localhost"),
    user=os.getenv("DB_USER"),
    password=os.getenv("DB_PASSWORD"),
    database=os.getenv("DB_NAME", "perf_lab"),
    allow_local_infile=True,
)
cur = conn.cursor(dictionary=True, buffered=True)

def drop_extra_indexes():
    cur.execute("SHOW INDEX FROM orders")
    names = {r["Key_name"] for r in cur.fetchall() if r["Key_name"] != "PRIMARY"}
    for n in names:
        cur.execute(f"DROP INDEX {n} ON orders")

def load(size):
    cur.execute("TRUNCATE TABLE orders")
    cur.execute(
        f"LOAD DATA LOCAL INFILE '{DATA_DIR}/orders_{size}.csv' INTO TABLE orders "
        "FIELDS TERMINATED BY ',' LINES TERMINATED BY '\\n'"
    )
    conn.commit()

results = []
for size in SIZES:
    load(size)
    for mode, index_sqls in MODES.items():
        drop_extra_indexes()
        for sql in index_sqls:
            cur.execute(sql)
        cur.execute("ANALYZE TABLE orders")
        cur.fetchall()

        for qname, q in QUERIES.items():
            cur.execute("EXPLAIN " + q)
            plan = cur.fetchone()

            times = []
            for _ in range(RUNS):
                t0 = time.perf_counter()
                cur.execute(q)
                rows = cur.fetchall()
                times.append((time.perf_counter() - t0) * 1000)

            avg_ms = statistics.mean(times[1:])      # اجرای اول (کش سرد) کنار گذاشته شد
            results.append({
                "size": size, "mode": mode, "query": qname,
                "avg_ms": round(avg_ms, 3), "row_count": len(rows),
                "type": plan["type"], "key": plan["key"], "explain_rows": plan["rows"], "extra": plan["Extra"],
            })
            print(size, mode, qname, round(avg_ms, 3), "ms", plan["type"], plan["key"])

with open("results.csv", "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=results[0].keys())
    w.writeheader()
    w.writerows(results)

drop_extra_indexes()
conn.close()

print(pd.read_csv("results.csv").to_string(index=False))