import csv, json, os, re, sys, tempfile
from datetime import datetime

NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")   # جلوگیری از اسم‌های خطرناک در SQL

# نوع‌های مجاز برای ستون‌هایی که کاربر خودش تعریف می‌کند (whitelist؛ چیز دیگری وارد SQL نمی‌شود)
SIMPLE_TYPES = {"TINYINT", "SMALLINT", "INT", "BIGINT", "FLOAT", "DOUBLE",
                "DATE", "DATETIME", "TIMESTAMP", "TEXT", "BOOL", "BOOLEAN"}
SIZED_TYPE_RE = re.compile(r"^(VARCHAR|CHAR)\(\d{1,4}\)$|^DECIMAL\(\d{1,2},\d{1,2}\)$")


# ---------- نوع ستون‌ها در حالت قدیمی (حدس از روی داده) ----------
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
    if k <= {"bool"}:
        return "TINYINT(1)"
    if k <= {"bool", "int"}:
        return "BIGINT"
    if k <= {"bool", "int", "float"}:
        return "DOUBLE"
    if k == {"datetime"}:
        return "DATETIME"
    if k == {"date"}:
        return "DATE"
    return "VARCHAR(255)" if c["maxlen"] <= 255 else "TEXT"


# ---------- خواندن و اعتبارسنجی ورودی ----------
def _check_name(value, what):
    if not isinstance(value, str) or not NAME_RE.match(value):
        raise ValueError(f"invalid {what}: {value!r}")
    return value


def _check_type(t, where):
    if not isinstance(t, str):
        raise ValueError(f"{where}: column type must be a string")
    up = re.sub(r"\s+", "", t).upper()
    if up in SIMPLE_TYPES or SIZED_TYPE_RE.match(up):
        return up
    raise ValueError(f"{where}: unsupported column type {t!r} "
                     "(allowed: int, bigint, float, double, decimal(p,s), varchar(n), "
                     "char(n), text, date, datetime, timestamp, bool)")


def _normalize_declared(data):
    """قالب کامل: {"database": ..., "tables": [ {name, columns, primary_key, foreign_keys, rows} ]}"""
    tables = data["tables"]
    if not isinstance(tables, list) or not tables:
        raise ValueError('"tables" must be a non-empty list')

    names = [_check_name(t.get("name") if isinstance(t, dict) else None, "table name") for t in tables]
    if len(set(names)) != len(names):
        raise ValueError("duplicate table names")
    col_names = {}

    records, meta = {}, {}
    for t in tables:
        name = t["name"]
        cols = t.get("columns")
        if not isinstance(cols, list) or not cols:
            raise ValueError(f"table {name}: needs a non-empty 'columns' list")
        decl, cnames = [], []
        for c in cols:
            if not isinstance(c, dict):
                raise ValueError(f"table {name}: each column must be an object with name/type")
            cn = _check_name(c.get("name"), f"column name in {name}")
            decl.append({"name": cn, "type": _check_type(c.get("type"), f"{name}.{cn}")})
            cnames.append(cn)
        if len(set(cnames)) != len(cnames):
            raise ValueError(f"table {name}: duplicate column names")
        col_names[name] = set(cnames)

        pk = t.get("primary_key") or []
        if isinstance(pk, str):
            pk = [pk]
        if not set(pk) <= set(cnames):
            raise ValueError(f"table {name}: primary_key refers to unknown column")

        rows = t.get("rows") or []
        if not isinstance(rows, list):
            raise ValueError(f"table {name}: 'rows' must be a list of arrays")
        for i, row in enumerate(rows):
            if not isinstance(row, list) or len(row) != len(cnames):
                raise ValueError(f"table {name}, row {i + 1}: expected an array of {len(cnames)} values")

        records[name] = [dict(zip(cnames, row)) for row in rows]
        meta[name] = {"columns": decl, "primary_key": list(pk), "foreign_keys": t.get("foreign_keys") or []}

    # کلیدهای خارجی بعد از شناخته‌شدن همه‌ی جدول‌ها بررسی می‌شوند
    for name, m in meta.items():
        fks = []
        for fk in m["foreign_keys"]:
            cols = fk.get("columns")
            ref_t = fk.get("ref_table")
            ref_c = fk.get("ref_columns")
            if isinstance(cols, str):
                cols = [cols]
            if isinstance(ref_c, str):
                ref_c = [ref_c]
            if not cols or not ref_c or len(cols) != len(ref_c):
                raise ValueError(f"table {name}: foreign key needs equal-length columns/ref_columns")
            if not set(cols) <= col_names[name]:
                raise ValueError(f"table {name}: foreign key uses unknown column")
            if ref_t not in col_names:
                raise ValueError(f"table {name}: foreign key refers to unknown table {ref_t!r}")
            if not set(ref_c) <= col_names[ref_t]:
                raise ValueError(f"table {name}: foreign key refers to unknown column in {ref_t}")
            fks.append({"columns": list(cols), "ref_table": ref_t, "ref_columns": list(ref_c)})
        m["foreign_keys"] = fks
    return records, meta


def normalize(data):
    """
    هر دو قالب را می‌پذیرد و (records, meta) برمی‌گرداند:
      records: {table: [ {col: value}, ... ]}
      meta   : {table: {"columns": [...] یا None, "primary_key": [...], "foreign_keys": [...]}}
    قالب قدیمی {"table": [records]} همان‌طور کار می‌کند (نوع‌ها حدس زده می‌شوند، meta خالی است).
    خطای ساختار به‌صورت ValueError پرتاب می‌شود.
    """
    if isinstance(data, dict) and isinstance(data.get("tables"), list):
        return _normalize_declared(data)

    if not isinstance(data, dict) or not data or not all(
        isinstance(v, list) and all(isinstance(r, dict) for r in v) for v in data.values()
    ):
        raise ValueError('JSON must be {"tables": [...]} or {"table": [ {record}, ... ]}')
    meta = {name: {"columns": None, "primary_key": None, "foreign_keys": []} for name in data}
    return data, meta


# ---------- ساخت و بارگذاری جدول ----------
def load_table(conn, name, records, meta=None):
    if not NAME_RE.match(name):
        raise ValueError(f"invalid table name: {name}")
    if not isinstance(records, list):
        raise ValueError("table records must be a list")
    if not records:
        raise ValueError("cannot create a table from empty records")
    if not all(isinstance(r, dict) for r in records):
        raise ValueError("table records must be dictionaries")

    if meta and meta.get("columns"):                       # ستون‌ها و کلید را کاربر تعریف کرده
        col_order = [c["name"] for c in meta["columns"]]
        defs = [f"`{c['name']}` {c['type']}" for c in meta["columns"]]
        if meta.get("primary_key"):
            defs.append("PRIMARY KEY (" + ", ".join(f"`{c}`" for c in meta["primary_key"]) + ")")
    else:                                                  # حدس از روی داده
        cols = infer_columns(records)
        for col in cols:
            if not NAME_RE.match(col):
                raise ValueError(f"invalid column name: {col}")
        col_order = list(cols)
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
                w.writerow([_cell(r.get(col)) for col in col_order])
        col_list = ", ".join(f"`{c}`" for c in col_order)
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
    records, meta = normalize(data)
    return {name: load_table(conn, name, recs, meta.get(name))
            for name, recs in records.items() if recs}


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