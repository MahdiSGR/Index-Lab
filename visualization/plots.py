# pyright: reportMissingModuleSource=false
import json, math
import pandas as pd
import matplotlib.pyplot as plt

from config import RESULTS_DIR, CHARTS_DIR

if not (RESULTS_DIR / "results.csv").exists():
    raise SystemExit("results.csv not found. Run core.benchmark first.")

df = pd.read_csv(RESULTS_DIR / "results.csv", skipinitialspace=True)
df.columns = df.columns.str.strip()
for c in df.columns:
    if pd.api.types.is_string_dtype(df[c]):
        df[c] = df[c].str.strip()

with open(RESULTS_DIR / "queries.json", encoding="utf-8") as f:
    queries = json.load(f)

qnames = list(queries)
MODE_ORDER = [m for m in ("none", "single", "composite") if m in set(df["mode"])]


def label(q):
    return f"{queries[q]['kind']}: {', '.join(queries[q]['cols'])}"


# نمودار ۱: یک نمودار برای هر کوئری (تعداد کوئری‌ها هر چقدر باشد)
n = len(qnames)
ncols = 3
nrows = math.ceil(n / ncols)
fig, axes = plt.subplots(nrows, ncols, figsize=(5 * ncols, 3.6 * nrows), squeeze=False)
for ax, q in zip(axes.flat, qnames):
    sub = df[df["query"] == q]
    for mode in MODE_ORDER:
        s = sub[sub["mode"] == mode].sort_values("size")
        ax.plot(s["size"], s["avg_ms"], marker="o", label=mode)
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_title(label(q), fontsize=9)
    ax.set_xlabel("rows")
    ax.set_ylabel("avg time (ms)")
    ax.grid(True, which="both", alpha=0.3)
    ax.legend(fontsize=8)
for ax in axes.flat[n:]:
    ax.axis("off")
fig.tight_layout()
fig.savefig(CHARTS_DIR / "time_vs_size.png", dpi=150)

# نمودار ۲: سرعت‌گرفتن نسبت به حالت بدون ایندکس، روی بزرگ‌ترین اندازه (بالای ۱ یعنی ایندکس کمک کرده)
big = df[df["fraction"] == df["fraction"].max()]
pivot = big.pivot_table(index="query", columns="mode", values="avg_ms").reindex(qnames)
others = [m for m in MODE_ORDER if m != "none"]
speed = pd.DataFrame({m: pivot["none"] / pivot[m] for m in others})
speed.index = [label(q) for q in speed.index]

ax = speed.plot.bar(figsize=(max(8, 0.8 * n), 5.5), logy=True)
ax.axhline(1, color="black", linestyle="--", linewidth=1)
ax.set_ylabel("speedup vs no index (x)")
ax.set_title("Speedup at largest size")
ax.grid(True, which="both", axis="y", alpha=0.3)
plt.xticks(rotation=60, ha="right", fontsize=8)
plt.tight_layout()
plt.savefig(CHARTS_DIR / "speedup.png", dpi=150)

# جدول کوئری‌ها (برای ضمیمه گزارش) و جدول EXPLAIN برای بزرگ‌ترین اندازه
qt = pd.DataFrame([
    {"query": q, "kind": v["kind"], "table": v["table"], "cols": ", ".join(v["cols"]), "sql": v["sql"]}
    for q, v in queries.items()
])
qt.to_csv(RESULTS_DIR / "queries_table.csv", index=False)

plan = big[["query", "kind", "mode", "type", "key", "explain_rows", "extra"]].fillna("-")
plan = plan.merge(qt[["query", "sql"]], on="query")
plan.to_csv(RESULTS_DIR / "explain_table.csv", index=False)

print(qt[["query", "sql"]].to_string(index=False))
print()
print(plan.drop(columns="sql").to_string(index=False))
