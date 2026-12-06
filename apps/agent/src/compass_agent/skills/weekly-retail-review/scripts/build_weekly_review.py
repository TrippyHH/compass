"""Deterministic weekly review SOP. Kept dependency-free for review and versioning."""

from __future__ import annotations


def build_weekly_review(baseline: dict, current: dict) -> dict:
    windows = (baseline, current)
    available = [window for window in windows if window.get("covered")]
    totals = []
    for window in available:
        rows = window.get("rows") or {}
        totals.append(
            {
                "start": window.get("start"),
                "end": window.get("end"),
                "paidCent": sum(int(value) for value in rows.values()),
            }
        )
    if len(available) < 2:
        return {
            "status": "needs_data",
            "totals": totals,
            "missing": [window for window in windows if not window.get("covered")],
            "channels": [],
            "tracking": [],
        }
    base_rows = baseline.get("rows") or {}
    current_rows = current.get("rows") or {}
    channels = []
    for code in sorted(set(base_rows) | set(current_rows)):
        base = int(base_rows.get(code, 0))
        now = int(current_rows.get(code, 0))
        channels.append(
            {"code": code, "baselineCent": base, "currentCent": now, "deltaCent": now - base}
        )
    channels.sort(key=lambda item: abs(item["deltaCent"]), reverse=True)
    tracking = [item for item in channels if item["deltaCent"] != 0][:3]
    base_total = int(totals[0]["paidCent"])
    current_total = int(totals[1]["paidCent"])
    return {
        "status": "ok",
        "totals": totals,
        "deltaCent": current_total - base_total,
        "channels": channels,
        "tracking": tracking,
    }
