import csv, json, os, re, sys, tempfile
from datetime import datetime

NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")   # جلوگیری از اسم‌های خطرناک در SQL


def _kind(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "float"
    if isinstance(v, str):
        for fmt, k in (("%Y-%m-%d %H:%M:%S", "datetime"), ("%Y-%m-%d", "date")):
            try:
                datetime.strptime(v, fmt)
                return k
            except ValueError:
                pass
    return "str"                      # رشته معمولی، لیست و دیکشنری


def _cell(v):
    if v is None:
        return r"\N"                  # NULL در LOAD DATA
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (dict, list)):
        v = json.dumps(v, ensure_ascii=False)
    if isinstance(v, str):
        return v.replace("\\", "\\\\")  # MySQL بک‌اسلش را escape تفسیر می‌کند
    return v


def infer_columns(records):
    cols = {}
    for r in records:
        for k, v in r.items():
            c = cols.setdefault(k, {"kinds": set(), "maxlen": 1})
            kind = _kind(v)
            if kind:
                c["kinds"].add(kind)
            if kind == "str":
                c["maxlen"] = max(c["maxlen"], len(str(_cell(v))))
    return cols


def sql_type(c):
    k = c["kinds"]
    if not k:
        return "VARCHAR(255)"
    if k == {"bool"}:
        return "TINYINT(1)"
    if k == {"int"}:
        return "BIGINT"
    if k <= {"int", "float"}:
        return "DOUBLE"
    if k == {"datetime"}:
        return "DATETIME"
    if k == {"date"}:
        return "DATE"
    return "VARCHAR(255)" if c["maxlen"] <= 255 else "TEXT"


def load_table(conn, name, records):
    if not NAME_RE.match(name):
        raise ValueError(f"invalid table name: {name}")
    cols = infer_columns(records)
    for col in cols:
        if not NAME_RE.match(col):
            raise ValueError(f"invalid column name: {col}")

    defs = [f"`{col}` {sql_type(c)}" for col, c in cols.items()]
    if "id" in cols and cols["id"]["kinds"] == {"int"}:
        ids = [r.get("id") for r in records]
        if None not in ids and len(set(ids)) == len(ids):
            defs.append("PRIMARY KEY (`id`)")

    cur = conn.cursor()
    cur.execute(f"DROP TABLE IF EXISTS `{name}`")
    cur.execute(f"CREATE TABLE `{name}` ({', '.join(defs)})")

    # JSON -> CSV موقت -> LOAD DATA (خیلی سریع‌تر از INSERT های تکی)
    fd, tmp = tempfile.mkstemp(suffix=".csv")
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, lineterminator="\n")
            for r in records:
                w.writerow([_cell(r.get(col)) for col in cols])
        col_list = ", ".join(f"`{c}`" for c in cols)
        cur.execute(
            f"LOAD DATA LOCAL INFILE '{tmp}' INTO TABLE `{name}` "
            "FIELDS TERMINATED BY ',' OPTIONALLY ENCLOSED BY '\"' "
            f"LINES TERMINATED BY '\\n' ({col_list})"
        )
        conn.commit()
    finally:
        os.remove(tmp)
    return len(records)


def load_json(conn, path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not all(
        isinstance(v, list) and all(isinstance(r, dict) for r in v) for v in data.values()
    ):
        raise ValueError('JSON must look like {"table": [ {record}, ... ]}')
    return {name: load_table(conn, name, recs) for name, recs in data.items() if recs}


if __name__ == "__main__":
    import mysql.connector
    from dotenv import load_dotenv
    from config import resolve_input

    load_dotenv()
    conn = mysql.connector.connect(
        host=os.getenv("DB_HOST", "localhost"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        database=os.getenv("DB_NAME", "perf_lab"),
        allow_local_infile=True,
    )
    print(load_json(conn, resolve_input(sys.argv[1])))
    cur = conn.cursor()
   
    cur.execute("SHOW TABLES")
    for (t,) in cur.fetchall():
        print("\n", t)
        cur.execute(f"DESCRIBE `{t}`")
        for row in cur.fetchall():
            print("  ", row[:4])
    conn.close()