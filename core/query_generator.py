import itertools, random
import math
from datetime import date, datetime
from decimal import Decimal


def lit(v):
    """تبدیل مقدار پایتون به literal امن SQL"""
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, datetime):
        return "'" + v.strftime("%Y-%m-%d %H:%M:%S") + "'"
    if isinstance(v, date):
        return "'" + v.isoformat() + "'"
    if isinstance(v, (int, float, Decimal)):
        if isinstance(v, float) and not math.isfinite(v):
            return "NULL"
        return str(v)
    return "'" + str(v).replace("\\", "\\\\").replace("'", "''") + "'"


def _sample_rows(cur, name, t, rng, k=3):
    """k ردیف تصادفی (قطعی با seed). اگر کلید اصلی عددی باشد از آن استفاده می‌کند تا سریع باشد."""
    pk = next((c["name"] for c in t["columns"]
               if c["key"] == "PRI" and c["category"] == "numeric"), None)
    rows = []
    if pk:
        cur.execute(f"SELECT MIN(`{pk}`) AS lo, MAX(`{pk}`) AS hi FROM `{name}`")
        r = cur.fetchone()
        for _ in range(k):
            x = rng.randint(int(r["lo"]), int(r["hi"]))
            cur.execute(f"SELECT * FROM `{name}` WHERE `{pk}` >= %s ORDER BY `{pk}` LIMIT 1", (x,))
            rows.append(cur.fetchone())
    else:
        for _ in range(k):
            cur.execute(f"SELECT * FROM `{name}` LIMIT 1 OFFSET %s", (rng.randrange(t["rows"]),))
            rows.append(cur.fetchone())
    return rows


def _quantile(cur, name, col, n, q):
    cur.execute(
        f"SELECT `{col}` AS v FROM `{name}` WHERE `{col}` IS NOT NULL "
        f"ORDER BY `{col}` LIMIT 1 OFFSET %s", (int(n * q),))
    r = cur.fetchone()
    return r["v"] if r else None


def generate_queries(conn, schema, seed=42, max_per_kind=3, range_width=0.01):
    rng = random.Random(seed)
    cur = conn.cursor(dictionary=True, buffered=True)
    queries = {}

    def add(qname, sql, table, kind, cols):
        queries[qname] = {"sql": sql, "table": table, "kind": kind, "cols": cols}

    def pick(items):
        return sorted(rng.sample(items, min(max_per_kind, len(items))))

    for name in sorted(schema):
        t = schema[name]
        if t["rows"] == 0:
            continue
        samples = _sample_rows(cur, name, t, rng)

        filt = [c for c in t["columns"]
                if c["key"] != "PRI" and c["category"] in ("numeric", "temporal", "text")]
        fnames = [c["name"] for c in filt]
        ordr = [c["name"] for c in filt if c["category"] in ("numeric", "temporal")]

        # 1) تساوی
        for i, col in enumerate(pick(fnames)):
            v = samples[i % len(samples)][col]
            if v is None:
                continue
            add(f"{name}__eq__{col}",
                f"SELECT * FROM `{name}` WHERE `{col}` = {lit(v)}",
                name, "equality", [col])

        # 2) بازه با گزینش‌پذیری ثابت (حدود ۱٪ ردیف‌ها)
        for col in pick(ordr):
            p = rng.uniform(0.05, 0.85)
            lo = _quantile(cur, name, col, t["rows"], p)
            hi = _quantile(cur, name, col, t["rows"], p + range_width)
            if lo is None or hi is None or lo == hi:
                continue
            add(f"{name}__range__{col}",
                f"SELECT * FROM `{name}` WHERE `{col}` BETWEEN {lit(lo)} AND {lit(hi)}",
                name, "range", [col])

        # 3) دو ستون با AND (مقدارها از یک ردیف واقعی، پس حتماً نتیجه دارد)
        for i, (a, b) in enumerate(pick(list(itertools.combinations(fnames, 2)))):
            row = samples[i % len(samples)]
            if row[a] is None or row[b] is None:
                continue
            add(f"{name}__and__{a}_{b}",
                f"SELECT * FROM `{name}` WHERE `{a}` = {lit(row[a])} AND `{b}` = {lit(row[b])}",
                name, "two_cols", [a, b])

        # 4) فیلتر + ORDER BY
        combos = [(a, b) for a in fnames for b in ordr if a != b]
        for i, (a, b) in enumerate(pick(combos)):
            v = samples[i % len(samples)][a]
            if v is None:
                continue
            add(f"{name}__order__{a}_{b}",
                f"SELECT * FROM `{name}` WHERE `{a}` = {lit(v)} ORDER BY `{b}`",
                name, "order_by", [a, b])

        # 5) JOIN روی کلید خارجی (تعریف‌شده یا حدس‌زده‌شده)
        for fk in t["fks"][:max_per_kind]:
            parent = schema.get(fk["ref_table"])
            if not parent or parent["rows"] == 0:
                continue
            v = _sample_rows(cur, fk["ref_table"], parent, rng, 1)[0][fk["ref_col"]]
            add(f"{name}__join__{fk['col']}",
                f"SELECT * FROM `{name}` c JOIN `{fk['ref_table']}` p "
                f"ON c.`{fk['col']}` = p.`{fk['ref_col']}` WHERE p.`{fk['ref_col']}` = {lit(v)}",
                name, "join", [fk["col"]])

    return queries


if __name__ == "__main__":
    import os
    import mysql.connector
    from dotenv import load_dotenv
    from config import BASE_DIR
    from core.schema_reader import read_schema

    load_dotenv(BASE_DIR / ".env")
    db = os.getenv("DB_NAME", "perf_lab")
    conn = mysql.connector.connect(
        host=os.getenv("DB_HOST", "localhost"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        database=db,
    )
    schema = read_schema(conn, db)
    qs = generate_queries(conn, schema)
    assert qs == generate_queries(conn, schema), "generation is not deterministic!"

    cur = conn.cursor(buffered=True)
    for qname, q in qs.items():
        cur.execute(q["sql"])
        print(f"{qname:34} {len(cur.fetchall()):>7} rows | {q['sql']}")
    conn.close()