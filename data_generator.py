import random, csv, sys
from datetime import datetime, timedelta

def generate(n, path, seed=42):
    rng = random.Random(seed)          # seed ثابت = هر بار همان داده
    statuses = ["new", "paid", "shipped", "cancelled"]
    start = datetime(2023, 1, 1)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        for i in range(1, n + 1):
            w.writerow([
                i,
                rng.randint(1, max(n // 10, 1)),   # تعداد مشتری متناسب با مقیاس
                rng.choice(statuses),
                (start + timedelta(seconds=rng.randint(0, 3 * 365 * 86400))).strftime("%Y-%m-%d %H:%M:%S"),
                round(rng.uniform(5, 500), 2),
            ])

if __name__ == "__main__":
    n = int(sys.argv[1])
    generate(n, f"orders_{n}.csv")