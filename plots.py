# pyright: reportMissingModuleSource=false
import pandas as pd
import matplotlib.pyplot as plt

df = pd.read_csv("results.csv")

QUERY_TITLES = {
    "q1_equality": "Q1: equality (status = 'paid')",
    "q2_range": "Q2: range (created_at)",
    "q3_two_cols": "Q3: two columns (customer_id + status)",
    "q4_order_by": "Q4: customer_id + ORDER BY created_at",
}
MODE_ORDER = ["none", "single", "composite"]

# نمودار ۱: چهار نمودار، یکی برای هر کوئری
fig, axes = plt.subplots(2, 2, figsize=(11, 8))
for ax, (q, title) in zip(axes.flat, QUERY_TITLES.items()):
    sub = df[df["query"] == q]
    for mode in MODE_ORDER:
        s = sub[sub["mode"] == mode].sort_values("size")
        ax.plot(s["size"], s["avg_ms"], marker="o", label=mode)
    ax.set_xscale("log")
    ax.set_yscale("log")
    ax.set_title(title)
    ax.set_xlabel("rows")
    ax.set_ylabel("avg time (ms)")
    ax.grid(True, which="both", alpha=0.3)
    ax.legend()
fig.tight_layout()
fig.savefig("time_vs_size.png", dpi=150)

# جدول پلن EXPLAIN برای بزرگ‌ترین اندازه
plan = df[df["size"] == df["size"].max()][
    ["query", "mode", "type", "key", "explain_rows", "extra"]
].fillna("-")
plan.to_csv("explain_table.csv", index=False)
print(plan.to_string(index=False))

print(pd.read_csv("explain_table.csv").to_string(index=False))