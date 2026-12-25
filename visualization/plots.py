# pyright: reportMissingModuleSource=false
import json
import math

import matplotlib
matplotlib.use("Agg")            # بدون پنجره؛ برای اجرا داخل UI/سرور لازم است
import matplotlib.pyplot as plt
import pandas as pd

from config import CHARTS_DIR, RESULTS_DIR


def label(queries, qname):
    query = queries.get(qname, {})
    kind = query.get("kind", "")
    cols = ", ".join(query.get("cols", []))
    return f"{kind}: {cols}" if kind or cols else qname


def create_plots(results_path=None, queries_path=None, charts_dir=None):
    """
    نمودارها و جدول‌ها را می‌سازد و برمی‌گرداند:
    {
      "charts":  [مسیر time_vs_size.png, مسیر speedup.png (اگر ساخته شد)],
      "queries": DataFrame کوئری‌ها,
      "explain": DataFrame پلن‌های اجرا در بزرگ‌ترین اندازه (یا None)
    }
    خطاها: FileNotFoundError / ValueError (نه SystemExit) تا UI بتواند نمایش بدهد.
    """
    results_path = results_path or RESULTS_DIR / "results.csv"
    queries_path = queries_path or RESULTS_DIR / "queries.json"
    charts_dir = charts_dir or CHARTS_DIR

    if not results_path.exists():
        raise FileNotFoundError("results.csv not found. Run the benchmark first.")
    if not queries_path.exists():
        raise FileNotFoundError("queries.json not found. Run the benchmark first.")

    df = pd.read_csv(results_path, skipinitialspace=True)
    df.columns = df.columns.str.strip()
    for column in df.columns:
        if pd.api.types.is_string_dtype(df[column]):
            df[column] = df[column].str.strip()
    if df.empty:
        raise ValueError("results.csv is empty")

    with open(queries_path, encoding="utf-8") as f:
        queries = json.load(f)

    qnames = list(queries)
    mode_order = (
        [mode for mode in ("none", "single", "composite") if mode in set(df["mode"])]
        if "mode" in df.columns else []
    )
    charts_dir.mkdir(parents=True, exist_ok=True)
    charts = []

    if qnames:
        ncols = min(3, len(qnames))
        nrows = math.ceil(len(qnames) / ncols)
        fig, axes = plt.subplots(nrows, ncols, figsize=(5 * ncols, 3.6 * nrows), squeeze=False)
        for ax, qname in zip(axes.flat, qnames):
            sub = df[df["query"] == qname]
            for mode in mode_order:
                mode_data = sub[sub["mode"] == mode].sort_values("size")
                ax.plot(mode_data["size"], mode_data["avg_ms"], marker="o", label=mode)
            ax.set_xscale("log")
            ax.set_yscale("log")
            ax.set_title(label(queries, qname), fontsize=9)
            ax.set_xlabel("rows")
            ax.set_ylabel("avg time (ms)")
            ax.grid(True, which="both", alpha=0.3)
            ax.legend(fontsize=8)
        for ax in axes.flat[len(qnames):]:
            ax.axis("off")
        fig.tight_layout()
        path = charts_dir / "time_vs_size.png"
        fig.savefig(path, dpi=150)
        plt.close(fig)
        charts.append(path)

    big = None
    if "fraction" in df.columns:
        big = df[df["fraction"] == df["fraction"].max()]
        if "mode" in df.columns and "avg_ms" in df.columns:
            pivot = big.pivot_table(index="query", columns="mode", values="avg_ms").reindex(qnames)
            others = [mode for mode in mode_order if mode != "none"]
            if "none" in pivot.columns and others:
                speed = pd.DataFrame({mode: pivot["none"] / pivot[mode] for mode in others})
                speed.index = [label(queries, qname) for qname in speed.index]
                fig, ax = plt.subplots(figsize=(max(8, 0.8 * len(qnames)), 5.5))
                speed.plot.bar(ax=ax, logy=True)
                ax.axhline(1, color="black", linestyle="--", linewidth=1)
                ax.set_ylabel("speedup vs no index (x)")
                ax.set_title("Speedup at largest size")
                ax.grid(True, which="both", axis="y", alpha=0.3)
                plt.setp(ax.get_xticklabels(), rotation=60, ha="right", fontsize=8)
                fig.tight_layout()
                path = charts_dir / "speedup.png"
                fig.savefig(path, dpi=150)
                plt.close(fig)
                charts.append(path)

    query_table = pd.DataFrame([
        {
            "query": qname,
            "kind": value["kind"],
            "table": value["table"],
            "cols": ", ".join(value["cols"]),
            "sql": value["sql"],
        }
        for qname, value in queries.items()
    ])
    output_dir = results_path.parent
    query_table.to_csv(output_dir / "queries_table.csv", index=False)

    explain = None
    plan_columns = ["query", "kind", "mode", "type", "key", "explain_rows", "extra"]
    if big is not None and all(column in df.columns for column in plan_columns):
        explain = big[plan_columns].fillna("-")
        explain = explain.merge(query_table[["query", "sql"]], on="query")
        explain.to_csv(output_dir / "explain_table.csv", index=False)

    return {"charts": charts, "queries": query_table, "explain": explain}


if __name__ == "__main__":
    out = create_plots()
    print(out["queries"][["query", "sql"]].to_string(index=False))
    print()
    if out["explain"] is not None:
        print(out["explain"].drop(columns="sql").to_string(index=False))