from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

INPUT_DIR = BASE_DIR / "inputs"
OUTPUT_DIR = BASE_DIR / "outputs"
RESULTS_DIR = OUTPUT_DIR / "results"
PLANS_DIR = OUTPUT_DIR / "plans"
CHARTS_DIR = OUTPUT_DIR / "charts"

# اگر پوشه‌ها وجود نداشتند، ساخته شوند
for d in (INPUT_DIR, RESULTS_DIR, PLANS_DIR, CHARTS_DIR):
    d.mkdir(parents=True, exist_ok=True)


def resolve_input(path_str):
    p = Path(path_str)
    return p if p.is_absolute() or p.exists() else INPUT_DIR / p

