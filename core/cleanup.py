import shutil
from config import INPUT_DIR, RESULTS_DIR, PLANS_DIR, CHARTS_DIR

KEEP = {".gitkeep"}


def _clear_dir(d, keep=()):
    d.mkdir(parents=True, exist_ok=True)
    for p in d.iterdir():
        if p.name in KEEP or p.name in keep:
            continue
        if p.is_dir():
            shutil.rmtree(p)
        else:
            p.unlink()


def clean_outputs():
    """همه‌ی خروجی‌های اجرای قبلی (نتایج، پلن‌ها، نمودارها) پاک می‌شوند."""
    for d in (RESULTS_DIR, PLANS_DIR, CHARTS_DIR):
        _clear_dir(d)


def clean_inputs(current_file, keep=("schema_example.json",)):
    """همه‌ی ورودی‌ها به‌جز فایل فعلی (و نمونه‌ی مرجع) پاک می‌شوند."""
    current = current_file.resolve()
    if current.parent != INPUT_DIR.resolve():
        shutil.copy2(current, INPUT_DIR / current.name)   # فایل بیرونی اول به inputs/ کپی می‌شود
    _clear_dir(INPUT_DIR, keep=set(keep) | {current.name})