from __future__ import annotations

import sqlite3
from typing import Any

from db import now_iso


def compute_plant_state(conn: sqlite3.Connection) -> dict[str, Any]:
    """Compute current AI metrics, risk meters, stock cover, and maintenance status."""
    settings_row = conn.execute("SELECT * FROM settings WHERE id = 1").fetchone()
    mode = settings_row["mode"] if settings_row else "Advisory"
    current_feed_setpoint = (
        float(settings_row["current_feed_setpoint"]) if settings_row else 20.0
    )

    reading_row = conn.execute(
        "SELECT * FROM readings ORDER BY id DESC LIMIT 1"
    ).fetchone()
    lab_row = conn.execute(
        "SELECT * FROM lab_results ORDER BY id DESC LIMIT 1"
    ).fetchone()
    stock_rows = conn.execute("SELECT * FROM stock ORDER BY material ASC").fetchall()
    equip_rows = conn.execute("SELECT * FROM equipment").fetchall()

    latest_reading = dict(reading_row) if reading_row else None
    latest_lab = dict(lab_row) if lab_row else None

    if latest_reading:
        straw_pct = float(latest_reading["straw_pct"])
        dung_pct = float(latest_reading["dung_pct"])
        algae_pct = float(latest_reading["algae_pct"])
        feed_rate = float(latest_reading["feed_rate"])
        ph = float(latest_reading["ph"])
    else:
        straw_pct, dung_pct, algae_pct = 50.0, 40.0, 10.0
        feed_rate = current_feed_setpoint
        ph = 7.1

    s = straw_pct / 100.0
    d = dung_pct / 100.0
    a = algae_pct / 100.0

    denom = s * 0.6 + d * 1.5 + a * 7.5
    cn_ratio = (s * 40.0 + d * 35.0 + a * 48.0) / denom if denom > 0 else 0.0

    if 20.0 <= cn_ratio <= 30.0:
        synergy = 1.1
    else:
        dist = (20.0 - cn_ratio) if cn_ratio < 20.0 else (cn_ratio - 30.0)
        synergy = max(0.6, 1.1 - 0.02 * dist)

    methane_yield = (s * 200.0 + d * 180.0 + a * 330.0) * synergy
    cbg_kg_day = feed_rate * 80.0 * methane_yield / 1000.0 * 0.717 * 0.97

    vfa = float(latest_lab["vfa"]) if latest_lab else 0.0
    lipid = float(latest_lab["lipid"]) if latest_lab else 0.0

    # Risk assessments
    if algae_pct > 25.0 or cn_ratio < 20.0:
        ammonia_risk = {
            "name": "Ammonia",
            "level": "high",
            "color": "red",
            "score": 88,
            "detail": (
                f"Algae {algae_pct:.0f}% (>25%) or C/N {cn_ratio:.1f} (<20)"
            ),
        }
    elif algae_pct >= 18.0 or cn_ratio < 21.5:
        ammonia_risk = {
            "name": "Ammonia",
            "level": "moderate",
            "color": "amber",
            "score": 55,
            "detail": f"Approaching threshold (Algae {algae_pct:.0f}%, C/N {cn_ratio:.1f})",
        }
    else:
        ammonia_risk = {
            "name": "Ammonia",
            "level": "low",
            "color": "green",
            "score": 20,
            "detail": f"Balanced nitrogen (Algae {algae_pct:.0f}%, C/N {cn_ratio:.1f})",
        }

    if straw_pct > 60.0:
        scum_risk = {
            "name": "Lipid / Scum",
            "level": "high",
            "color": "red",
            "score": 86,
            "detail": f"Straw share {straw_pct:.0f}% (>60%)",
        }
    elif straw_pct >= 50.0 or lipid > 10.0:
        scum_risk = {
            "name": "Lipid / Scum",
            "level": "moderate",
            "color": "amber",
            "score": 52,
            "detail": f"Straw {straw_pct:.0f}%, lab lipid {lipid:.1f}%",
        }
    else:
        scum_risk = {
            "name": "Lipid / Scum",
            "level": "low",
            "color": "green",
            "score": 20,
            "detail": f"Straw {straw_pct:.0f}% within safe mixing limit",
        }

    if ph < 7.0 or vfa > 2000.0:
        acid_risk = {
            "name": "Acidification",
            "level": "high",
            "color": "red",
            "score": 94 if ph < 6.5 else 82,
            "detail": f"pH {ph:.2f} (<7.0) or VFA {vfa:.0f} mg/L (>2000)",
        }
    elif ph < 7.15 or vfa > 1500.0:
        acid_risk = {
            "name": "Acidification",
            "level": "moderate",
            "color": "amber",
            "score": 56,
            "detail": f"pH {ph:.2f}, VFA {vfa:.0f} mg/L",
        }
    else:
        acid_risk = {
            "name": "Acidification",
            "level": "low",
            "color": "green",
            "score": 18,
            "detail": f"pH {ph:.2f} and VFA {vfa:.0f} mg/L healthy",
        }

    plc_alarm = bool(latest_reading and ph < 6.5)
    plc_alarm_text = "PLC would stop the feed pump." if plc_alarm else None

    # Stock & days of cover
    share_map = {"straw": s, "dung": d, "algae": a}
    stock_items = []
    stock_alerts = []
    for row in stock_rows:
        mat = row["material"]
        tonnes = float(row["tonnes"])
        daily_use = feed_rate * share_map.get(mat, 0.0)
        days_cover = round(tonnes / daily_use, 1) if daily_use > 0 else None
        is_low = days_cover is not None and days_cover < 7.0
        item = {
            "material": mat,
            "tonnes": round(tonnes, 2),
            "daily_use": round(daily_use, 2),
            "days_of_cover": days_cover,
            "low_stock": is_low,
            "status": "red" if (days_cover is not None and days_cover < 3.0) else ("amber" if is_low else "green"),
            "updated_at": row["updated_at"],
        }
        stock_items.append(item)
        if is_low:
            stock_alerts.append(item)

    # Equipment maintenance status
    order = {"Blower": 0, "Compressor": 1, "Feed pump": 2, "Mixer": 3}
    equipment_list = []
    for row in sorted(equip_rows, key=lambda r: order.get(r["name"], 99)):
        total_h = float(row["total_hours"])
        last_srv_h = float(row["last_service_hours"])
        limit_h = float(row["service_limit"])
        since_srv = max(0.0, total_h - last_srv_h)
        pct = (since_srv / limit_h * 100.0) if limit_h > 0 else 0.0
        if pct > 100.0:
            eq_status = "red"
        elif pct >= 80.0:
            eq_status = "amber"
        else:
            eq_status = "green"
        equipment_list.append(
            {
                "name": row["name"],
                "total_hours": round(total_h, 1),
                "hours_since_service": round(since_srv, 1),
                "service_limit": round(limit_h, 1),
                "usage_pct": round(pct, 1),
                "status": eq_status,
                "last_serviced_at": row["last_serviced_at"],
            }
        )

    risks = [ammonia_risk, scum_risk, acid_risk]
    has_red_risk = any(r["color"] == "red" for r in risks)
    has_amber_risk = any(r["color"] == "amber" for r in risks)
    has_red_equip = any(e["status"] == "red" for e in equipment_list)
    has_amber_equip = any(e["status"] == "amber" for e in equipment_list)

    if plc_alarm or has_red_risk or has_red_equip:
        overall_status = "red"
        overall_label = "Action Required"
    elif has_amber_risk or has_amber_equip or len(stock_alerts) > 0:
        overall_status = "amber"
        overall_label = "Attention Needed"
    else:
        overall_status = "green"
        overall_label = "All Systems Normal"

    return {
        "has_reading": latest_reading is not None,
        "overall_status": overall_status,
        "overall_label": overall_label,
        "plc_alarm": plc_alarm,
        "plc_alarm_text": plc_alarm_text,
        "mode": mode,
        "current_feed_setpoint": round(current_feed_setpoint, 2),
        "kpis": {
            "predicted_cbg_kg_day": round(cbg_kg_day, 1) if latest_reading else 0.0,
            "cn_ratio": round(cn_ratio, 2),
            "cn_in_range": 20.0 <= cn_ratio <= 30.0,
            "synergy": round(synergy, 3),
            "methane_yield": round(methane_yield, 1),
        },
        "risks": {
            "ammonia": ammonia_risk,
            "scum": scum_risk,
            "acidification": acid_risk,
        },
        "latest_reading": latest_reading,
        "latest_lab": latest_lab,
        "stock": stock_items,
        "stock_alerts": stock_alerts,
        "equipment": equipment_list,
    }


def _evaluate_rule(state: dict[str, Any]) -> tuple[str, float, str]:
    """Return (recommendation_text, feed_change_pct, reason_code) from rule-based state."""
    reading = state["latest_reading"]
    lab = state["latest_lab"]
    cn = state["kpis"]["cn_ratio"]
    ph = float(reading["ph"])
    straw_pct = float(reading["straw_pct"])
    algae_pct = float(reading["algae_pct"])
    vfa = float(lab["vfa"]) if lab else 0.0

    if ph < 6.5:
        return (
            "Critical acidification (pH < 6.5): reduce feed by 25% immediately. PLC would stop the feed pump.",
            -25.0,
            "critical_acid",
        )
    if ph < 7.0 or vfa > 2000.0:
        return (
            f"Acids rising (pH {ph:.2f}, VFA {vfa:.0f} mg/L), reduce feed by 15%.",
            -15.0,
            "high_acid",
        )
    if cn < 20.0 or algae_pct > 25.0:
        return (
            f"C/N low ({cn:.1f}) or algae high ({algae_pct:.0f}%), add straw or reduce algae and trim feed by 10%.",
            -10.0,
            "ammonia_risk",
        )
    if straw_pct > 60.0:
        return (
            f"Straw share high ({straw_pct:.0f}% > 60%), scum risk elevated; reduce straw and trim feed by 10%.",
            -10.0,
            "scum_risk",
        )
    if ph < 7.15 or vfa > 1500.0:
        return (
            f"Mild acid trend (pH {ph:.2f}, VFA {vfa:.0f} mg/L), reduce feed by 8% to stabilize.",
            -8.0,
            "mild_acid",
        )
    if cn > 30.0:
        return (
            f"C/N ratio high ({cn:.1f} > 30), add dung or algae to boost nitrogen.",
            0.0,
            "high_cn",
        )
    if state["stock_alerts"]:
        mats = ", ".join(item["material"] for item in state["stock_alerts"])
        return (
            f"Low stock cover (<7 days) for {mats}; schedule delivery and reduce feed by 10%.",
            -10.0,
            "low_stock",
        )
    return (
        "Digester balanced and stable; increase feed by 5% to boost CBG output.",
        5.0,
        "optimal",
    )


def recalculate_ai(conn: sqlite3.Connection, create_recommendation: bool = True) -> dict[str, Any]:
    """Recalculate AI state and optionally record a new rule-based recommendation."""
    state = compute_plant_state(conn)
    if not create_recommendation or not state["has_reading"]:
        return state

    text, feed_change_pct, reason_code = _evaluate_rule(state)
    base_setpoint = float(state["current_feed_setpoint"])
    if base_setpoint <= 0:
        base_setpoint = float(state["latest_reading"]["feed_rate"])

    proposed_setpoint = round(max(1.0, base_setpoint * (1.0 + feed_change_pct / 100.0)), 2)
    mode = state["mode"]
    ts = now_iso()

    if mode == "Auto":
        status = "auto-applied"
    elif mode == "Semi-auto":
        status = "auto-applied" if abs(feed_change_pct) <= 10.0 else "pending"
    else:
        status = "pending"

    conn.execute(
        """
        INSERT INTO recommendations (
            text, status, time, feed_change_pct, proposed_feed_setpoint, reason_code
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (text, status, ts, feed_change_pct, proposed_setpoint, reason_code),
    )

    if status == "auto-applied":
        conn.execute(
            "UPDATE settings SET current_feed_setpoint = ?, updated_at = ? WHERE id = 1",
            (proposed_setpoint, ts),
        )

    return compute_plant_state(conn)
