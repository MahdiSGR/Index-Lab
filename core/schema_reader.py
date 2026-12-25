import re

NUMERIC = {"tinyint", "smallint", "mediumint", "int", "bigint", "decimal", "float", "double"}
TEMPORAL = {"date", "datetime", "timestamp"}
TEXT = {"char", "varchar", "text", "mediumtext", "longtext"}


def _quote_identifier(name):
    return "`" + name.replace("`", "``") + "`"


def _category(data_type):
    if data_type in NUMERIC:
        return "numeric"
    if data_type in TEMPORAL:
        return "temporal"
    if data_type in TEXT:
        return "text"
    return "other"


def read_schema(conn, db_name):
    cur = conn.cursor(dictionary=True)
    schema = {}

    cur.execute("""
        SELECT TABLE_NAME AS tbl, COLUMN_NAME AS col, DATA_TYPE AS dtype, COLUMN_KEY AS ckey
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = %s
        ORDER BY TABLE_NAME, ORDINAL_POSITION
    """, (db_name,))
    for r in cur.fetchall():
        t = schema.setdefault(r["tbl"], {"columns": [], "indexes": {}, "fks": [], "rows": 0})
        t["columns"].append({
            "name": r["col"],
            "type": r["dtype"],
            "category": _category(r["dtype"]),
            "key": r["ckey"],            # PRI / UNI / MUL / ''
        })

    cur.execute("""
        SELECT TABLE_NAME AS tbl, INDEX_NAME AS idx, COLUMN_NAME AS col, SEQ_IN_INDEX AS seq
        FROM INFORMATION_SCHEMA.STATISTICS
        WHERE TABLE_SCHEMA = %s
        ORDER BY TABLE_NAME, INDEX_NAME, SEQ_IN_INDEX
    """, (db_name,))
    for r in cur.fetchall():
        schema[r["tbl"]]["indexes"].setdefault(r["idx"], []).append(r["col"])

    cur.execute("""
        SELECT TABLE_NAME AS tbl, COLUMN_NAME AS col,
               REFERENCED_TABLE_NAME AS ref_tbl, REFERENCED_COLUMN_NAME AS ref_col
        FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE
        WHERE TABLE_SCHEMA = %s AND REFERENCED_TABLE_NAME IS NOT NULL
    """, (db_name,))
    for r in cur.fetchall():
        schema[r["tbl"]]["fks"].append(
            {"col": r["col"], "ref_table": r["ref_tbl"], "ref_col": r["ref_col"], "declared": True}
        )

    for name, t in schema.items():
        cur.execute(f"SELECT COUNT(*) AS n FROM {_quote_identifier(name)}")
        t["rows"] = cur.fetchone()["n"]

    _guess_relations(schema)
    return schema


def apply_declared_fks(schema, meta):
    """
    کلیدهای خارجی‌ای که کاربر در JSON تعریف کرده جای حدس‌ها می‌نشینند.
    برای جدول‌هایی که ستون‌هایشان را کاربر تعریف کرده، حدس‌های x_id حذف می‌شوند.
    (کلید خارجی چندستونی به چند جفت تک‌ستونی شکسته می‌شود؛ مولد کوئری فعلاً JOIN تک‌ستونی می‌سازد.)
    """
    for name, m in meta.items():
        if name not in schema or not m.get("columns"):
            continue
        schema[name]["fks"] = []
        for fk in m.get("foreign_keys", []):
            if fk["ref_table"] not in schema:        # جدول مرجع خالی بوده و بارگذاری نشده
                continue
            for col, ref_col in zip(fk["columns"], fk["ref_columns"]):
                schema[name]["fks"].append(
                    {"col": col, "ref_table": fk["ref_table"], "ref_col": ref_col, "declared": True}
                )


def _guess_relations(schema):
    """جدول‌هایی که از JSON ساخته شده‌اند کلید خارجی ندارند؛
    ستون x_id را به جدول x / xs / xes که ستون id (کلید اصلی) دارد وصل می‌کنیم."""
    pk_tables = {
        name for name, t in schema.items()
        if any(c["name"] == "id" and c["key"] == "PRI" for c in t["columns"])
    }
    for name, t in schema.items():
        known = {fk["col"] for fk in t["fks"]}
        for c in t["columns"]:
            m = re.fullmatch(r"(.+)_id", c["name"])
            if not m or c["name"] in known or c["category"] != "numeric":
                continue
            base = m.group(1)
            candidates = [base, base + "s", base + "es"]
            if base.endswith("y") and len(base) > 1:
                candidates.append(base[:-1] + "ies")
            for cand in candidates:
                if cand in pk_tables and cand != name:
                    t["fks"].append(
                        {"col": c["name"], "ref_table": cand, "ref_col": "id", "declared": False}
                    )
                    break


if __name__ == "__main__":
    import os, json
    import mysql.connector
    from dotenv import load_dotenv

    load_dotenv()
    db = os.getenv("DB_NAME", "perf_lab")
    conn = mysql.connector.connect(
        host=os.getenv("DB_HOST", "localhost"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        database=db,
    )
    print(json.dumps(read_schema(conn, db), indent=2, ensure_ascii=False))
    conn.close()