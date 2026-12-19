"""Generate the synthetic claims dataset used by CareLens.

Deterministic (seeded) and 100% fictional: no real patients, no real
providers, no PHI. Run once; the output CSV is committed to the repo so
anyone can reproduce the exact same runs.

    python scripts/generate_data.py
"""

import csv
import random
from datetime import date, timedelta
from pathlib import Path

random.seed(20261218)

OUT = Path(__file__).resolve().parent.parent / "data" / "claims.csv"

PAYERS = ["Aetna", "Cigna", "UnitedHealthcare", "BlueCross", "MedicareAdv"]
PROVIDERS = [
    "Northgate Medical Center",
    "Riverside General Hospital",
    "Lakeside Clinic",
    "Summit Orthopedics",
    "Harborview Pediatrics",
    "Elm Street Family Practice",
    "Cascade Imaging Center",
    "Metro Urgent Care",
]
SERVICE_LINES = ["Cardiology", "Orthopedics", "Imaging", "Primary Care", "Pediatrics", "Urgent Care"]
DIAGNOSES = ["I10", "E11.9", "M54.5", "J06.9", "Z00.00", "M25.561", "R07.9", "J45.909"]
STATUSES = ["paid", "paid", "paid", "paid", "paid", "paid", "denied", "denied", "pending", "paid"]


def main() -> None:
    start = date(2026, 1, 1)
    rows = []
    for i in range(600):
        billed = round(random.uniform(45, 4200), 2)
        status = random.choice(STATUSES)
        paid = billed if status == "paid" else 0.0
        rows.append(
            {
                "claim_id": f"CLM-{100000 + i}",
                "patient_ref": f"PAT-{random.randint(1000, 1240):04d}",
                "provider": random.choice(PROVIDERS),
                "payer": random.choice(PAYERS),
                "service_line": random.choice(SERVICE_LINES),
                "diagnosis": random.choice(DIAGNOSES),
                "service_date": (start + timedelta(days=random.randint(0, 334))).isoformat(),
                "billed_amount": f"{billed:.2f}",
                "paid_amount": f"{paid:.2f}",
                "status": status,
            }
        )
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} rows to {OUT}")


if __name__ == "__main__":
    main()
