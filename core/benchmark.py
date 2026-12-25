import argparse, csv, json, os, statistics, time
import mysql.connector
from dotenv import load_dotenv
from core.cleanup import clean_outputs, clean_inputs
from config import BASE_DIR, RESULTS_DIR, resolve_input
from core.json_loader import load_table, normalize
from core.schema_reader import read_schema, apply_declared_fks
from core.query_generator import generate_queries

load_dotenv(BASE_DIR / ".env")

RUNS = 6                              # اجرای اول دور ریخته می‌شود، ۵ تای بعدی میانگین می‌شود
TEXT_TYPES = {"text", "mediumtext", "longtext"}
DEFAULT_FRACTIONS = (0.01, 0.1, 1.0)


def parse_args(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("json_path")
    p.add_argument("--fractions", type=float, nargs="+", default=list(DEFAULT_FRACTIONS),
                   help="سهمی از ردیف‌های هر جدول برای هر اندازه")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--out", default="results.csv",
               help="نام فایل خروجی (داخل outputs/results ذخیره می‌شود)")
    p.add_argument("--clean-inputs", action="store_true",
               help="ورودی‌های قدیمی inputs/ را پاک می‌کند (فقط فایل فعلی می‌ماند)")
    return p.parse_args(argv)


def connect():
    """اتصال به دیتابیس از روی .env؛ (conn, db_name) برمی‌گرداند."""
    db = os.getenv("DB_NAME", "perf_lab")
    conn = mysql.connector.connect(
        host=os.getenv("DB_HOST", "localhost"),
        user=os.getenv("DB_USER"),
        password=os.getenv("DB_PASSWORD"),
        database=db,
        allow_local_infile=True,
    )
    return conn, db


def load_size(conn, data, fraction, meta=None):
    if fraction <= 0:
        raise ValueError("fractions must be positive")
    sizes = {}
    for name, recs in data.items():
        n = max(1, int(len(recs) * fraction))
        sizes[name] = load_table(conn, name, recs[:n], (meta or {}).get(name))   # n ردیف اول: زیرمجموعه تودرتو
    return sizes


def drop_extra_indexes(cur, tables):
    for t in tables:
        cur.execute(f"SHOW INDEX FROM `{t}`")
        names = {
            r.get("Key_name", r.get("key_name"))
            for r in cur.fetchall()
            if r.get("Key_name", r.get("key_name")) not in (None, "PRIMARY")
        }
        for n in names:
            cur.execute(f"DROP INDEX `{n}` ON `{t}`")


def build_modes(schema, queries):
    """ایندکس‌های هر حالت را از روی ستون‌های کوئری‌های تولیدشده می‌سازد."""
    ctype = {(t, c["name"]): c["type"] for t, d in schema.items() for c in d["columns"]}

    def expr(t, col):                 # ستون TEXT برای ایندکس طول پیشوند می‌خواهد
        return f"`{col}`(100)" if ctype.get((t, col)) in TEXT_TYPES else f"`{col}`"

    single, composite = [], []
    seen_s, seen_c = set(), set()
    for q in queries.values():
        t, cols = q["table"], tuple(q["cols"])
        for col in cols:
            if (t, col) not in seen_s:
                seen_s.add((t, col))
                single.append(f"CREATE INDEX idx_s{len(single)} ON `{t}` ({expr(t, col)})")
        if len(cols) > 1 and (t, cols) not in seen_c:
            seen_c.add((t, cols))
            composite.append(
                f"CREATE INDEX idx_c{len(composite)} ON `{t}` ({', '.join(expr(t, c) for c in cols)})")
    return {"none": [], "single": single, "composite": composite}


def measure(cur, sql):
    cur.execute("EXPLAIN " + sql)
    plans = cur.fetchall()
    if not plans:
        raise RuntimeError("EXPLAIN returned no execution plan")
    plan = next((p for p in plans if p.get("table") == "c"), plans[0])   # در JOIN ردیف جدول اصلی (c)

    times = []
    for _ in range(RUNS):
        t0 = time.perf_counter()
        cur.execute(sql)
        rows = cur.fetchall()
        times.append((time.perf_counter() - t0) * 1000)
    return plan, len(rows), statistics.mean(times[1:])   # اجرای اول (کش سرد) کنار گذاشته شد


def run_benchmark(data, fractions=DEFAULT_FRACTIONS, seed=42, out="results.csv", progress=print):
    """
    هسته‌ی آزمایش؛ هم از خط فرمان و هم از رابط کاربری صدا زده می‌شود.

    data      : محتوای JSON ورودی: قالب کامل {"tables": [...]} یا قالب ساده {"table": [record, ...]}
    progress  : تابعی که پیام‌های پیشرفت را می‌گیرد (پیش‌فرض print؛ در UI می‌شود چیز دیگری داد)
    خروجی     : {"results_path", "queries_path", "results", "queries"}
    خطاها     : ValueError / RuntimeError پرتاب می‌شود (نه SystemExit) تا UI بتواند نشانشان بدهد.
    """
    data, meta = normalize(data)       # هر دو قالب JSON را می‌پذیرد؛ ValueError اگر ساختار غلط باشد
    data = {k: v for k, v in data.items() if v}
    if not data:
        raise ValueError("input has no non-empty tables")
    fractions = sorted(fractions)
    if not fractions or fractions[0] <= 0:
        raise ValueError("fractions must be positive")

    clean_outputs()                   # فقط خروجی‌های اجرای قبلی پاک می‌شود
    conn, db = connect()
    cur = conn.cursor(dictionary=True, buffered=True)
    try:
        # ۱) روی کوچک‌ترین اندازه، ساختار را بخوان و کوئری‌ها را بساز (یک بار)
        load_size(conn, data, fractions[0], meta)
        schema = {t: s for t, s in read_schema(conn, db).items() if t in data}
        apply_declared_fks(schema, meta)
        queries = generate_queries(conn, schema, seed=seed)
        if not queries:
            raise RuntimeError("no benchmark queries were generated")
        modes = build_modes(schema, queries)
        queries_path = RESULTS_DIR / "queries.json"
        with open(queries_path, "w", encoding="utf-8") as f:
            json.dump(queries, f, indent=2, ensure_ascii=False)
        progress(f"{len(queries)} queries generated; indexes: "
                 f"single={len(modes['single'])}, composite={len(modes['composite'])}")

        # ۲) همان کوئری‌ها روی همه اندازه‌ها و همه حالت‌ها
        results = []
        for frac in fractions:
            sizes = load_size(conn, data, frac, meta)
            for mode, index_sqls in modes.items():
                drop_extra_indexes(cur, schema)
                for sql in index_sqls:
                    try:
                        cur.execute(sql)
                    except mysql.connector.Error as e:
                        progress(f"  skipped index: {sql} -> {e}")
                for t in schema:
                    cur.execute(f"ANALYZE TABLE `{t}`")
                    cur.fetchall()

                for qname, q in queries.items():
                    plan, nrows, avg_ms = measure(cur, q["sql"])
                    results.append({
                        "size": sizes[q["table"]], "fraction": frac, "mode": mode,
                        "query": qname, "table": q["table"], "kind": q["kind"],
                        "avg_ms": round(avg_ms, 3), "row_count": nrows,
                        "type": plan["type"], "key": plan["key"],
                        "explain_rows": plan["rows"], "extra": plan["Extra"],
                    })
                    progress(f"{sizes[q['table']]} {mode} {qname} "
                             f"{round(avg_ms, 3)} ms {plan['type']} {plan['key']}")

        out_path = RESULTS_DIR / out
        with open(out_path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=results[0].keys())
            w.writeheader()
            w.writerows(results)
        progress(f"saved {out_path} and {queries_path}")
        return {"results_path": out_path, "queries_path": queries_path,
                "results": results, "queries": queries}
    finally:
        try:
            drop_extra_indexes(cur, [t for t in data])   # حتی اگر وسط کار خطا شد ایندکس‌ها پاک شوند
        except mysql.connector.Error:
            pass
        conn.close()


def main():
    args = parse_args()
    input_path = resolve_input(args.json_path)
    if not input_path.exists():
        raise SystemExit(f"input file not found: {input_path}")
    if args.clean_inputs:
        clean_inputs(input_path)

    with open(input_path, encoding="utf-8") as f:
        data = json.load(f)
    try:
        run_benchmark(data, fractions=args.fractions, seed=args.seed, out=args.out)
    except (ValueError, RuntimeError) as e:
        raise SystemExit(str(e))


if __name__ == "__main__":
    main()