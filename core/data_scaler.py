"""
تولید داده‌ی بیشتر از روی ساختار جدول‌ها و ردیف‌های نمونه.

ورودی: همان قالب کامل JSON ({"tables": [...]}) + تعداد ردیف دلخواه برای هر جدول.
خروجی: همان قالب با ردیف‌های تازه (ردیف‌های نمونه فقط برای یادگرفتن توزیع مقدارها استفاده می‌شوند).

قواعد:
- کلید اصلی تک‌ستونیِ عددی: ۱ تا N؛ کلید اصلی رشته‌ای: col_1, col_2, ...
- کلید خارجی: مقدار از ردیف‌های واقعی جدول والد انتخاب می‌شود. انتخاب طوری است که هر «پیشوندِ» جدول فرزند
  فقط به همان‌اندازه‌ی پیشوندِ جدول والد اشاره کند؛ پس بارگذاری سهمی از ردیف‌ها (fractions) ارجاع‌ها را (تقریباً) نمی‌شکند.
  (در جدول با کلید اصلی ترکیبی، ردیف‌های تکراریِ اوایل جدول کنار گذاشته می‌شوند و در اندازه‌های خیلی ریز، مثل ۰٫۱٪،
  درصد کمی از ارجاع‌ها بیرون از پیشوند می‌افتد؛ از ۱٪ به بالا عملاً صفر است.)
- ستون عددی/تاریخ: یکنواخت در بازه‌ی نمونه‌ها. ستون رشته‌ای: اگر در نمونه‌ها مقدار تکراری دیده شود
  (دسته‌ای مثل status) از همان مقدارها؛ وگرنه مقدارهای تقریباً یکتا به شکل col_k.
- اگر در نمونه‌ها NULL دیده شود، با همان نسبت NULL تولید می‌شود.
"""
import random
import re
from datetime import datetime, timedelta

from core.json_loader import normalize

MAX_ROWS = 5_000_000
MAX_RETRIES = 20
DATE_FMT = "%Y-%m-%d"
DT_FMT = "%Y-%m-%d %H:%M:%S"
INT_LIMITS = {"TINYINT": 127, "SMALLINT": 32767, "INT": 2147483647, "BIGINT": 2 ** 63 - 1}


def _kind(t):
    t = t.upper()
    if t in INT_LIMITS:
        return "int"
    if t in ("FLOAT", "DOUBLE") or t.startswith("DECIMAL"):
        return "float"
    if t in ("BOOL", "BOOLEAN"):
        return "bool"
    if t == "DATE":
        return "date"
    if t in ("DATETIME", "TIMESTAMP"):
        return "datetime"
    return "str"


def _max_len(t):
    m = re.fullmatch(r"(?:VARCHAR|CHAR)\((\d+)\)", t.upper())
    return int(m.group(1)) if m else None


def _decimal_ps(t):
    m = re.fullmatch(r"DECIMAL\((\d+),(\d+)\)", t.upper())
    return (int(m.group(1)), int(m.group(2))) if m else None


def _parse_dt(v, fmt):
    try:
        return datetime.strptime(str(v), fmt)
    except ValueError:
        return None


def _make_gen(col, t, samples, n_rows):
    """(تابع تولید مقدار، احتمال NULL) را از روی نمونه‌های یک ستون می‌سازد."""
    kind, T = _kind(t), t.upper()
    vals = [s.get(col) for s in samples]
    nn = [v for v in vals if v is not None]
    null_p = (len(vals) - len(nn)) / len(vals) if vals else 0.0

    if kind == "int":
        limit = INT_LIMITS[T]
        nums = [int(v) for v in nn]
        lo, hi = (min(nums), max(nums)) if nums else (1, min(1000, limit))
        if lo == hi:
            hi = min(lo + 1000, limit)
        return (lambda rng: rng.randint(lo, hi)), null_p

    if kind == "float":
        ps = _decimal_ps(T)
        scale = ps[1] if ps else (4 if T in ("FLOAT", "DOUBLE") else 2)
        cap = 10 ** (ps[0] - ps[1]) - 1 if ps else 1e9
        nums = [float(v) for v in nn]
        lo, hi = (min(nums), max(nums)) if nums else (0.0, min(1000.0, cap))
        if lo == hi:
            hi = min(lo + 1000.0, cap)
        return (lambda rng: round(rng.uniform(lo, hi), scale)), null_p

    if kind == "bool":
        p = sum(bool(v) for v in nn) / len(nn) if nn else 0.5
        return (lambda rng: rng.random() < p), null_p

    if kind in ("date", "datetime"):
        fmt = DATE_FMT if kind == "date" else DT_FMT
        parsed = [d for d in (_parse_dt(v, fmt) for v in nn) if d]
        if parsed and min(parsed) != max(parsed):
            lo, hi = min(parsed), max(parsed)
        else:
            lo, hi = datetime(2020, 1, 1), datetime(2024, 12, 31)
        if kind == "date":
            days = (hi - lo).days
            return (lambda rng: (lo + timedelta(days=rng.randint(0, days))).strftime(DATE_FMT)), null_p
        secs = int((hi - lo).total_seconds())
        return (lambda rng: (lo + timedelta(seconds=rng.randint(0, secs))).strftime(DT_FMT)), null_p

    # رشته
    maxlen = _max_len(T)
    strs = [str(v) for v in nn]
    if strs and len(set(strs)) < len(strs):            # تکرار دیده شده: ستون دسته‌ای
        return (lambda rng: rng.choice(strs)), null_p
    card = max(10, n_rows // 2)

    def gen(rng):
        v = f"{col}_{rng.randrange(card)}"
        return v[:maxlen] if maxlen else v
    return gen, null_p


def _table_order(meta):
    """جدول‌های والد قبل از فرزند؛ در صورت حلقه، به ترتیب ورودی ادامه می‌دهد."""
    deps = {t: {fk["ref_table"] for fk in m["foreign_keys"] if fk["ref_table"] != t} for t, m in meta.items()}
    order, remaining, cyclic = [], list(meta), False
    while remaining:
        ready = [t for t in remaining if not (deps[t] & set(remaining))]
        if not ready:
            ready, cyclic = [remaining[0]], True
        order.append(ready[0])
        remaining.remove(ready[0])
    return order, cyclic


def _build_table(name, m, samples, N, seed, rows_store, idx_store, records):
    cols = m["columns"]
    names = [c["name"] for c in cols]
    types = {c["name"]: c["type"] for c in cols}
    idx = {n: i for i, n in enumerate(names)}
    pk, fks = m["primary_key"], m["foreign_keys"]
    fk_cols = {c for fk in fks for c in fk["columns"]}
    rng = random.Random(f"{seed}:{name}")

    seq_col = seq_kind = None
    if len(pk) == 1 and pk[0] not in fk_cols:
        k = _kind(types[pk[0]])
        if k in ("int", "str"):
            seq_col, seq_kind = pk[0], k
            if k == "int" and N > INT_LIMITS[types[pk[0]].upper()]:
                raise ValueError(f"table {name}: primary key type {types[pk[0]]} cannot hold {N:,} rows")
            ml = _max_len(types[pk[0]])
            if k == "str" and ml and len(str(N)) > ml:
                raise ValueError(f"table {name}: primary key type {types[pk[0]]} cannot hold {N:,} rows")

    gens = {c: _make_gen(c, types[c], samples, N) for c in names if c not in fk_cols and c != seq_col}
    need_unique = bool(pk) and seq_col is None
    pk_idx = [idx[c] for c in pk]
    rows, seen, skipped = [], set(), 0

    def make_row(i):
        row = [None] * len(names)
        for fk in fks:
            parent = fk["ref_table"]
            src, pidx = None, None
            if parent == name:                                   # کلید خارجی به خود جدول
                if rows:
                    src, pidx = rows[rng.randrange(len(rows))], idx
            elif parent in rows_store and rows_store[parent]:
                Np = len(rows_store[parent])
                upper = max(1, (i + 1) * Np // N)                # پیشوند فرزند ← پیشوند والد
                src, pidx = rows_store[parent][rng.randrange(upper)], idx_store[parent]
            elif records.get(parent):                            # حلقه‌ی وابستگی: از ردیف‌های نمونه
                src = records[parent][rng.randrange(len(records[parent]))]
            for c, rc in zip(fk["columns"], fk["ref_columns"]):
                if src is None:
                    row[idx[c]] = None
                else:
                    row[idx[c]] = src[pidx[rc]] if pidx is not None else src.get(rc)
        for c, (gen, null_p) in gens.items():
            row[idx[c]] = None if (null_p and rng.random() < null_p) else gen(rng)
        if seq_col:
            if seq_kind == "int":
                row[idx[seq_col]] = i + 1
            else:
                v = f"{seq_col}_{i + 1}"
                ml = _max_len(types[seq_col])
                row[idx[seq_col]] = str(i + 1) if ml and len(v) > ml else v
        return row

    for i in range(N):
        for _ in range(MAX_RETRIES if need_unique else 1):
            row = make_row(i)
            if not need_unique:
                break
            key = tuple(row[j] for j in pk_idx)
            if key not in seen:
                seen.add(key)
                break
        else:
            skipped += 1
            continue
        rows.append(row)
    return rows, idx, skipped


def scale_spec(spec, targets, seed=42):
    """
    spec    : قالب کامل {"tables": [...]}
    targets : {نام جدول: تعداد ردیف}؛ جدولی که در targets نباشد دست‌نخورده می‌ماند
    خروجی   : (spec جدید، لیست هشدارها)؛ خطا به‌صورت ValueError
    """
    records, meta = normalize(spec)                       # اعتبارسنجی ساختار
    if not isinstance(spec, dict) or not isinstance(spec.get("tables"), list):
        raise ValueError("scaling needs the full format with a 'tables' key")
    for t, n in targets.items():
        if t not in meta:
            raise ValueError(f"unknown table in targets: {t}")
        if not isinstance(n, int) or not 1 <= n <= MAX_ROWS:
            raise ValueError(f"row count for {t} must be between 1 and {MAX_ROWS:,}")

    warnings = []
    order, cyclic = _table_order(meta)
    if cyclic:
        warnings.append("بین جدول‌ها وابستگی حلقه‌ای هست؛ در آن بخش، کلیدهای خارجی از ردیف‌های نمونه انتخاب شدند.")

    rows_store, idx_store, new_rows = {}, {}, {}
    for name, m in meta.items():                           # جدول‌های بدون هدف: همان ردیف‌های واقعی، به‌عنوان والد
        if name not in targets:
            names = [c["name"] for c in m["columns"]]
            rows_store[name] = [[r.get(c) for c in names] for r in records[name]]
            idx_store[name] = {n: i for i, n in enumerate(names)}
    for name in order:
        if name not in targets:
            continue
        rows, idx, skipped = _build_table(name, meta[name], records[name], targets[name], seed,
                                          rows_store, idx_store, records)
        rows_store[name], idx_store[name], new_rows[name] = rows, idx, rows
        if skipped:
            warnings.append(f"جدول {name}: فقط {len(rows):,} ردیفِ یکتا از {targets[name]:,} ممکن بود (کلید اصلی ترکیبی).")

    out = {k: v for k, v in spec.items() if k != "tables"}
    out["tables"] = [dict(t, rows=new_rows[t["name"]]) if t["name"] in new_rows else t for t in spec["tables"]]
    return out, warnings