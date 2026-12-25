import hashlib
import json
import sys
from pathlib import Path

# ریشه‌ی پروژه به مسیر ایمپورت اضافه می‌شود تا config / core / visualization پیدا شوند
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pandas as pd
import streamlit as st

from config import INPUT_DIR, RESULTS_DIR
from core.benchmark import run_benchmark
from core.cleanup import clean_inputs
from core.data_scaler import scale_spec, MAX_ROWS
from core.json_loader import normalize
from visualization.plots import create_plots

st.set_page_config(page_title="آزمایشگاه مقایسه عملکرد پایگاه داده", layout="wide")
st.title("آزمایشگاه مقایسه عملکرد پایگاه داده")
st.caption("داده‌ی خودت را بده؛ برنامه خودش کوئری می‌سازد و حالت‌های «بدون ایندکس / تک‌ستونی / ترکیبی» را مقایسه می‌کند.")

TYPE_OPTIONS = ["int", "bigint", "float", "double", "decimal(10,2)", "varchar(50)",
                "varchar(255)", "text", "date", "datetime", "bool"]


# =====================================================================
# توابع کمکی
# =====================================================================
def parse_fractions(text):
    try:
        vals = sorted({float(x) for x in text.replace("،", ",").split(",") if x.strip()})
    except ValueError:
        raise ValueError("اندازه‌ها باید عدد و با کاما جدا شده باشند، مثلاً 0.01, 0.1, 1")
    if not vals or any(v <= 0 or v > 1 for v in vals):
        raise ValueError("هر اندازه باید بین 0 (باز) و 1 باشد.")
    return vals


def _dtype(t):
    t = t.lower()
    if t in ("int", "bigint", "tinyint", "smallint"):
        return "Int64"
    if t in ("float", "double") or t.startswith("decimal"):
        return "float64"
    if t in ("bool", "boolean"):
        return "boolean"
    return "string"


def _col_config(t):
    d = _dtype(t)
    if d == "Int64":
        return st.column_config.NumberColumn(step=1)
    if d == "float64":
        return st.column_config.NumberColumn()
    if d == "boolean":
        return st.column_config.CheckboxColumn()
    return st.column_config.TextColumn(help="تاریخ‌ها را به شکل 2024-01-31 یا 2024-01-31 10:00:00 بنویس")


def _py(v, t):
    """مقدار سلول جدول ویرایشگر را به مقدار ساده‌ی پایتون (قابل ذخیره در JSON) تبدیل می‌کند."""
    if v is None or (not isinstance(v, str) and pd.isna(v)):
        return None
    d = _dtype(t)
    if d == "Int64":
        return int(v)
    if d == "float64":
        return float(v)
    if d == "boolean":
        return bool(v)
    return str(v)


def _empty_rows(cols):
    return pd.DataFrame({n: pd.Series(dtype=_dtype(t)) for n, t in cols})


# =====================================================================
# ساخت دستی جدول
# =====================================================================
def _add_table():
    S = st.session_state
    tid = S["next_id"]
    S["next_id"] += 1
    S["tables"][tid] = {
        "cols_init": pd.DataFrame([{"name": "id", "type": "int", "primary_key": True}]),
        "rows_init": None, "rows_sig": None, "ver": 0,
    }


def manual_builder():
    """رابط ساخت دستی؛ در پایان دیکشنری قالب کامل JSON را برمی‌گرداند."""
    S = st.session_state
    S.setdefault("tables", {})
    S.setdefault("next_id", 1)
    S.setdefault("fks", [])           # [{"child": tid, "col": str, "parent": tid, "pcol": str}]
    if not S["tables"]:
        _add_table()

    st.markdown("**۱) جدول‌ها:** برای هر جدول ستون‌ها را تعریف کن و بعد ردیف‌ها را وارد کن (یا CSV آپلود کن).")
    if st.button("➕ افزودن جدول"):
        _add_table()
        st.rerun()

    current = {}                      # tid -> {"name", "cols": [(name,type,pk)], "rows": DataFrame}
    for tid in list(S["tables"]):
        info = S["tables"][tid]
        name = S.get(f"name_{tid}", f"table{tid}")
        with st.expander(f"جدول: {name}", expanded=True):
            top = st.columns([4, 1])
            name = top[0].text_input("نام جدول (انگلیسی، بدون فاصله)", value=f"table{tid}", key=f"name_{tid}")
            if top[1].button("🗑 حذف جدول", key=f"del_{tid}", disabled=len(S["tables"]) == 1):
                del S["tables"][tid]
                S["fks"] = [f for f in S["fks"] if tid not in (f["child"], f["parent"])]
                st.rerun()

            st.caption("ستون‌ها (ستون‌های تیک‌خورده‌ی primary_key کلید اصلی می‌شوند)")
            cols_df = st.data_editor(
                info["cols_init"], key=f"cols_{tid}", num_rows="dynamic", width="stretch",
                column_config={
                    "name": st.column_config.TextColumn("name", required=True),
                    "type": st.column_config.SelectboxColumn("type", options=TYPE_OPTIONS, required=True),
                    "primary_key": st.column_config.CheckboxColumn("primary_key"),
                },
            )
            cols = []
            for _, r in cols_df.iterrows():
                n = r.get("name")
                if isinstance(n, str) and n.strip() and isinstance(r.get("type"), str):
                    cols.append((n.strip(), r["type"], bool(r.get("primary_key"))))

            if not cols:
                st.info("حداقل یک ستون تعریف کن.")
                current[tid] = {"name": name.strip(), "cols": [], "rows": None}
                continue

            sig = hashlib.md5("|".join(f"{n}:{t}" for n, t, _ in cols).encode()).hexdigest()[:8]
            st.caption("ردیف‌ها — با تغییر نام یا نوع ستون‌ها، ردیف‌های این جدول پاک می‌شوند.")

            up = st.file_uploader("یا آپلود CSV (با سطر عنوان؛ نام ستون‌ها باید با بالا یکی باشد)",
                                  type=["csv"], key=f"csv_{tid}_{info['ver']}")
            if up is not None:
                try:
                    df = pd.read_csv(up)
                    missing = [n for n, _, _ in cols if n not in df.columns]
                    if missing:
                        raise ValueError("ستون‌های زیر در CSV نیستند: " + ", ".join(missing))
                    df = df[[n for n, _, _ in cols]]
                    for n, t, _ in cols:
                        df[n] = df[n].astype(_dtype(t))
                    info["rows_init"], info["rows_sig"] = df, sig
                    info["ver"] += 1
                    st.rerun()
                except (ValueError, TypeError) as e:
                    st.error(f"خواندن CSV ناموفق بود: {e}")

            init = info["rows_init"] if info["rows_sig"] == sig else _empty_rows([(n, t) for n, t, _ in cols])
            rows_df = st.data_editor(
                init, key=f"rows_{tid}_{info['ver']}_{sig}", num_rows="dynamic", width="stretch",
                column_config={n: _col_config(t) for n, t, _ in cols},
            )
            current[tid] = {"name": name.strip(), "cols": cols, "rows": rows_df}

    # ---- روابط ----
    st.markdown("**۲) روابط (کلید خارجی):** اختیاری؛ اگر نگویی، ستون‌هایی مثل `customer_id` حدس زده نمی‌شوند.")
    names = {tid: c["name"] for tid, c in current.items() if c["cols"]}
    if len(names) >= 2:
        c = st.columns([2, 2, 2, 2, 1])
        child = c[0].selectbox("جدول فرزند", list(names), format_func=names.get, key="fk_child")
        col = c[1].selectbox("ستون", [n for n, _, _ in current[child]["cols"]], key="fk_col")
        parent = c[2].selectbox("جدول والد", [t for t in names if t != child], format_func=names.get, key="fk_parent")
        pcol = c[3].selectbox("ستون والد", [n for n, _, _ in current[parent]["cols"]], key="fk_pcol")
        c[4].write("")
        if c[4].button("افزودن"):
            S["fks"].append({"child": child, "col": col, "parent": parent, "pcol": pcol})
            st.rerun()
    for i, f in enumerate(list(S["fks"])):
        if f["child"] in names and f["parent"] in names:
            row = st.columns([6, 1])
            row[0].write(f"`{names[f['child']]}.{f['col']}` → `{names[f['parent']]}.{f['pcol']}`")
            if row[1].button("حذف", key=f"fkdel_{i}"):
                S["fks"].pop(i)
                st.rerun()

    # ---- ساخت دیکشنری JSON ----
    tables = []
    for tid, c in current.items():
        cols = c["cols"]
        rows = []
        if c["rows"] is not None and cols:
            df = c["rows"].dropna(how="all")
            for tup in df[[n for n, _, _ in cols]].itertuples(index=False):
                rows.append([_py(v, t) for v, (_, t, _) in zip(tup, cols)])
        tables.append({
            "name": c["name"],
            "columns": [{"name": n, "type": t} for n, t, _ in cols],
            "primary_key": [n for n, _, pk in cols if pk],
            "foreign_keys": [
                {"columns": [f["col"]], "ref_table": current[f["parent"]]["name"], "ref_columns": [f["pcol"]]}
                for f in S["fks"] if f["child"] == tid and f["parent"] in current
            ],
            "rows": rows,
        })
    return {"database": "manual", "tables": tables}


# =====================================================================
# انتخاب روش ورود داده
# =====================================================================
mode = st.radio("روش ورود داده", ["آپلود JSON", "ساخت دستی جدول"], horizontal=True)

data, source_name = None, "manual_input.json"
if mode == "آپلود JSON":
    uploaded = st.file_uploader("فایل JSON داده‌ها", type=["json"])
    if uploaded is not None:
        try:
            data = json.load(uploaded)
            source_name = Path(uploaded.name).name
        except json.JSONDecodeError as e:
            st.error(f"فایل JSON نامعتبر است: {e}")
else:
    data = manual_builder()

records = meta = None
if data:
    try:
        records, meta = normalize(data)          # هر دو قالب JSON؛ ValueError اگر ساختار غلط باشد
        records = {n: r for n, r in records.items() if r}
        if not records:
            raise ValueError("همه‌ی جدول‌ها خالی‌اند؛ حداقل یک جدول باید ردیف داشته باشد.")
    except ValueError as e:
        st.error(f"ورودی نامعتبر است: {e}")
        records = None

if records:
    st.divider()
    st.subheader("پیش‌نمایش داده")
    tabs = st.tabs([f"{name} ({len(recs):,})" for name, recs in records.items()])
    for tab, (name, recs) in zip(tabs, records.items()):
        with tab:
            m = meta.get(name) or {}
            if m.get("columns"):
                st.caption("کلید اصلی: " + (", ".join(m["primary_key"]) or "—") + " | کلید خارجی: " +
                           ("، ".join(f"{', '.join(f['columns'])} → {f['ref_table']}" for f in m["foreign_keys"]) or "—"))
            st.dataframe(pd.DataFrame(recs[:50]), width="stretch")

    if mode == "ساخت دستی جدول":
        st.download_button("دانلود این ورودی به‌شکل JSON", json.dumps(data, ensure_ascii=False, indent=2),
                           file_name="my_schema.json", mime="application/json")

    c1, c2 = st.columns(2)
    frac_text = c1.text_input("اندازه‌ها (سهمی از ردیف‌های هر جدول)", "0.01, 0.1, 1.0")
    seed = c2.number_input("seed", value=42, step=1)

    # ---- مقیاس داده ----
    st.divider()
    st.subheader("مقیاس داده (اختیاری)")
    declared = isinstance(data, dict) and isinstance(data.get("tables"), list)
    run_data = data
    if not declared:
        st.caption("تولید داده‌ی بیشتر فقط برای قالب کامل (ساخت دستی، یا JSON با کلید tables) در دسترس است.")
    elif st.checkbox("با ردیف‌های بالا فقط الگو بگیر و داده‌ی بیشتر تولید کن"):
        st.caption("ردیف‌های نمونه فقط برای یادگرفتن بازه‌ی مقدارها استفاده می‌شوند. کلیدهای اصلی یکتا و "
                   "کلیدهای خارجی همیشه به ردیف واقعی والد اشاره می‌کنند. ستونی که در نمونه‌ها مقدار تکراری دارد "
                   "دسته‌ای (مثل status) و بقیه‌ی ستون‌های رشته‌ای تقریباً یکتا تولید می‌شوند.")
        tnames = [t["name"] for t in data["tables"]]
        targets, cols = {}, st.columns(min(len(tnames), 4))
        for k, tn in enumerate(tnames):
            targets[tn] = int(cols[k % len(cols)].number_input(
                f"ردیف‌های {tn}", min_value=1, max_value=MAX_ROWS, value=100_000, step=10_000, key=f"target_{tn}"))
        if max(targets.values()) > 500_000:
            st.warning("بیش از ۵۰۰ هزار ردیف در یک جدول، حافظه‌ی زیادی مصرف می‌کند و زمان آزمایش را زیاد می‌کند.")

        sig = hashlib.md5(json.dumps([data, targets, int(seed)], ensure_ascii=False,
                                     sort_keys=True, default=str).encode()).hexdigest()
        if st.button("تولید داده"):
            try:
                with st.spinner("در حال تولید داده..."):
                    scaled, warns = scale_spec(data, targets, seed=int(seed))
                st.session_state["scaled"] = {"sig": sig, "data": scaled, "warnings": warns}
            except ValueError as e:
                st.error(f"تولید داده ناموفق بود: {e}")

        sc = st.session_state.get("scaled")
        if sc and sc["sig"] == sig:
            run_data = sc["data"]
            st.success("داده تولید شد: " + "، ".join(f"{t['name']}: {len(t['rows']):,}" for t in run_data["tables"]))
            for w in sc["warnings"]:
                st.warning(w)
            names_ = [t["name"] for t in run_data["tables"]]
            for tab, t in zip(st.tabs(names_), run_data["tables"]):
                with tab:
                    st.dataframe(pd.DataFrame(t["rows"][:50], columns=[c["name"] for c in t["columns"]]),
                                 width="stretch")
        else:
            run_data = None
            st.info("برای اجرا با داده‌ی مقیاس‌شده اول «تولید داده» را بزن (یا تیک را بردار).")

    # ---- هشدار اندازه ----
    if run_data is None:
        counts = {}
    elif declared:
        counts = {t["name"]: len(t["rows"]) for t in run_data["tables"]}
    else:
        counts = {n: len(r) for n, r in records.items()}
    if counts and max(counts.values()) < 1000:
        st.warning(f"بزرگ‌ترین جدول فقط {max(counts.values()):,} ردیف دارد. با داده‌ی کم، تفاوت ایندکس‌ها "
                   "قابل‌اندازه‌گیری نیست و نتیجه بیشتر نویز است.")

    if st.button("اجرای آزمایش", type="primary", disabled=run_data is None):
        try:
            fractions = parse_fractions(frac_text)
        except ValueError as e:
            st.error(str(e))
        else:
            # ورودی در inputs/ ذخیره و ورودی‌های قدیمی پاک می‌شوند
            INPUT_DIR.mkdir(parents=True, exist_ok=True)
            saved = INPUT_DIR / source_name
            saved.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            clean_inputs(saved)

            lines = []
            log_box = st.empty()

            def progress(msg):
                lines.append(str(msg))
                log_box.code("\n".join(lines[-12:]), language=None)

            try:
                with st.spinner("آزمایش در حال اجراست..."):
                    run_benchmark(run_data, fractions=fractions, seed=int(seed), progress=progress)
                    st.session_state["out"] = create_plots()
                log_box.empty()
                st.success("آزمایش تمام شد.")
            except Exception as e:
                st.session_state.pop("out", None)
                st.error(f"اجرا با خطا متوقف شد: {e}")


# =====================================================================
# نتایج (بعد از هر rerun هم می‌مانند)
# =====================================================================
out = st.session_state.get("out")
if out:
    st.divider()
    st.header("نتایج")
    for chart in out["charts"]:
        st.image(str(chart), width="stretch")

    if out["explain"] is not None:
        st.subheader("پلن اجرا (EXPLAIN) در بزرگ‌ترین اندازه")
        st.dataframe(out["explain"], width="stretch")
    st.subheader("کوئری‌های تولیدشده")
    st.dataframe(out["queries"], width="stretch")

    results_csv = RESULTS_DIR / "results.csv"
    if results_csv.exists():
        st.download_button("دانلود results.csv", results_csv.read_bytes(),
                           file_name="results.csv", mime="text/csv")