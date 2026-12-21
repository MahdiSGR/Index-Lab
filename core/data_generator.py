import random, csv, json, sys
from datetime import datetime, timedelta

STATUSES = ["new", "paid", "shipped", "cancelled"]

def rows(n, seed=42):
    rng = random.Random(seed)
    start = datetime(2023, 1, 1)
    for i in range(1, n + 1):
        yield {
            "id": i,
            "customer_id": rng.randint(1, max(n // 10, 1)),
            "status": rng.choice(STATUSES),
            "created_at": (start + timedelta(seconds=rng.randint(0, 3 * 365 * 86400))).strftime("%Y-%m-%d %H:%M:%S"),
            "amount": round(rng.uniform(5, 500), 2),
        }

def generate(n, path, seed=42):          # همان CSV قبلی
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        for r in rows(n, seed):
            w.writerow(r.values())

def generate_json(n, path, seed=42):
    with open(path, "w") as f:
        json.dump({"orders": list(rows(n, seed))}, f)

if __name__ == "__main__":
    n = int(sys.argv[1])
    fmt = sys.argv[2] if len(sys.argv) > 2 else "csv"
    if fmt == "json":
        generate_json(n, f"orders_{n}.json")
    else:
        generate(n, f"orders_{n}.csv")