"""Tools the CareLens agent can call over the synthetic claims dataset.

Each tool is a plain function returning JSON-serialisable data. The agent
wraps every call in a ``gen_ai.execute_tool`` span (see agent.py).
"""

from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "claims.csv"

VALID_GROUPINGS = ("provider", "payer", "service_line", "status")


def _load() -> list[dict]:
    with DATA_PATH.open(newline="") as fh:
        return list(csv.DictReader(fh))


_ROWS: list[dict] | None = None


def rows() -> list[dict]:
    global _ROWS
    if _ROWS is None:
        _ROWS = _load()
    return _ROWS


def _matches(row_value: str, filter_value: str | None) -> bool:
    """Case-insensitive categorical match.

    The dataset stores canonical spellings (``"Imaging"``, ``"Cigna"``),
    but callers — language models included — routinely pass another
    case (``"imaging"``). A filter must match the category it names,
    so comparison ignores case and surrounding whitespace.
    """
    if filter_value is None:
        return True
    return row_value.casefold() == filter_value.strip().casefold()


def dataset_overview() -> dict:
    data = rows()
    return {
        "row_count": len(data),
        "columns": list(data[0].keys()) if data else [],
        "providers": sorted({r["provider"] for r in data}),
        "payers": sorted({r["payer"] for r in data}),
        "service_lines": sorted({r["service_line"] for r in data}),
        "statuses": sorted({r["status"] for r in data}),
        "date_range": [
            min(r["service_date"] for r in data),
            max(r["service_date"] for r in data),
        ],
    }


def aggregate_costs(group_by: str, payer: str | None = None) -> dict:
    """Sum billed/paid amounts grouped by provider, payer, service_line or status."""
    if group_by not in VALID_GROUPINGS:
        raise ValueError(
            f"invalid group_by {group_by!r}; expected one of {', '.join(VALID_GROUPINGS)}"
        )
    totals: dict[str, dict[str, float]] = defaultdict(
        lambda: {"billed": 0.0, "paid": 0.0, "claims": 0}
    )
    for r in rows():
        if payer and not _matches(r["payer"], payer):
            continue
        bucket = totals[r[group_by]]
        bucket["billed"] += float(r["billed_amount"])
        bucket["paid"] += float(r["paid_amount"])
        bucket["claims"] += 1
    return {
        key: {
            "billed": round(v["billed"], 2),
            "paid": round(v["paid"], 2),
            "claims": v["claims"],
        }
        for key, v in sorted(totals.items())
    }


def top_providers(n: int = 3, by: str = "billed") -> dict:
    if by not in ("billed", "paid"):
        raise ValueError("by must be 'billed' or 'paid'")
    totals = aggregate_costs("provider")
    ranked = sorted(
        totals.items(), key=lambda kv: kv[1][by], reverse=True
    )[: max(1, min(int(n), 10))]
    return {name: vals for name, vals in ranked}


def denial_rate(payer: str | None = None, service_line: str | None = None) -> dict:
    total = 0
    denied = 0
    for r in rows():
        if payer and not _matches(r["payer"], payer):
            continue
        if service_line and not _matches(r["service_line"], service_line):
            continue
        total += 1
        if r["status"] == "denied":
            denied += 1
    result = {
        "claims_considered": total,
        "denied": denied,
        "filter": {"payer": payer, "service_line": service_line},
    }
    if total:
        result["denial_rate_pct"] = round(100.0 * denied / total, 2)
    else:
        # A rate over zero rows is undefined, not 0%. Returning 0.0 here
        # once let the agent report a confident "0.0% denial rate" for a
        # filter that matched nothing — so say so explicitly instead.
        result["denial_rate_pct"] = None
        result["no_matching_claims"] = True
    return result


TOOLS = {
    "dataset_overview": {
        "fn": dataset_overview,
        "description": "Schema, row count, distinct providers/payers/service lines and date range of the claims dataset.",
        "parameters": {},
    },
    "aggregate_costs": {
        "fn": aggregate_costs,
        "description": "Sum billed and paid amounts grouped by provider, payer, service_line or status. Optional payer filter.",
        "parameters": {"group_by": "provider|payer|service_line|status", "payer": "optional"},
    },
    "top_providers": {
        "fn": top_providers,
        "description": "Top N providers ranked by billed or paid amount.",
        "parameters": {"n": "int (default 3)", "by": "billed|paid"},
    },
    "denial_rate": {
        "fn": denial_rate,
        "description": "Share of denied claims, optionally filtered by payer and/or service_line.",
        "parameters": {"payer": "optional", "service_line": "optional"},
    },
}


def tool_definitions() -> list[dict]:
    return [
        {"type": "function", "name": name, "description": spec["description"],
         "parameters": spec["parameters"]}
        for name, spec in TOOLS.items()
    ]
