from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from ai import compute_plant_state, recalculate_ai
from db import (
    EQUIPMENT_LIMITS,
    get_connection,
    init_db,
    now_iso,
    seed_sample_data,
    sync_equipment_hours,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
PAGES_DIR = os.path.join(BASE_DIR, "pages")
STATIC_DIR = os.path.join(BASE_DIR, "static")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    conn = get_connection()
    try:
        readings_count = conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0]
        lab_count = conn.execute("SELECT COUNT(*) FROM lab_results").fetchone()[0]
        deliveries_count = conn.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0]
        if readings_count == 0 and lab_count == 0 and deliveries_count == 0:
            seed_sample_data(conn)
            recalculate_ai(conn, create_recommendation=True)
            conn.commit()
    finally:
        conn.close()
    yield


app = FastAPI(title="BioPlant AI", lifespan=lifespan)
os.makedirs(STATIC_DIR, exist_ok=True)
os.makedirs(PAGES_DIR, exist_ok=True)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


# ---------- Pydantic Models ----------


class ReadingIn(BaseModel):
    ph: float = Field(..., ge=4.0, le=9.5)
    temperature: float = Field(..., ge=15.0, le=70.0)
    biogas_flow: float = Field(..., ge=0.0, le=5000.0)
    ch4: float = Field(..., ge=0.0, le=100.0)
    h2s: float = Field(..., ge=0.0, le=10000.0)
    feed_rate: float = Field(..., ge=0.0, le=500.0)
    straw_pct: float = Field(..., ge=0.0, le=100.0)
    dung_pct: float = Field(..., ge=0.0, le=100.0)
    algae_pct: float = Field(..., ge=0.0, le=100.0)
    blower_hours: float = Field(..., ge=0.0, le=100000.0)
    compressor_hours: float = Field(..., ge=0.0, le=100000.0)
    feed_pump_hours: float = Field(..., ge=0.0, le=100000.0)
    mixer_hours: float = Field(..., ge=0.0, le=100000.0)

    @model_validator(mode="after")
    def check_split_sum(self) -> "ReadingIn":
        total = self.straw_pct + self.dung_pct + self.algae_pct
        if abs(total - 100.0) > 0.05:
            raise ValueError(f"Feed split must total 100% (currently {total:.1f}%).")
        return self


class LabResultIn(BaseModel):
    sample_type: Literal["straw", "dung", "algae", "digestate"]
    sample_date: str = Field(..., min_length=8, max_length=20)
    vfa: float = Field(..., ge=0.0, le=25000.0)
    lipid: float = Field(..., ge=0.0, le=100.0)
    bmp: float = Field(..., ge=0.0, le=1000.0)
    cn_ratio: float = Field(..., ge=1.0, le=150.0)
    notes: str = Field(default="", max_length=500)


class StockUpdateIn(BaseModel):
    straw: float = Field(..., ge=0.0, le=50000.0)
    dung: float = Field(..., ge=0.0, le=50000.0)
    algae: float = Field(..., ge=0.0, le=50000.0)


class DeliveryIn(BaseModel):
    supplier: str = Field(..., min_length=1, max_length=120)
    material: Literal["straw", "dung", "algae"]
    quantity: float = Field(..., gt=0.0, le=5000.0)
    delivery_date: str = Field(..., min_length=8, max_length=20)


class ModeIn(BaseModel):
    mode: Literal["Advisory", "Semi-auto", "Auto"]


# ---------- HTML Page Routes ----------


@app.get("/", include_in_schema=False)
def landing_page():
    return FileResponse(os.path.join(PAGES_DIR, "index.html"))


@app.get("/operator", include_in_schema=False)
def operator_page():
    return FileResponse(os.path.join(PAGES_DIR, "operator.html"))


@app.get("/lab", include_in_schema=False)
def lab_page():
    return FileResponse(os.path.join(PAGES_DIR, "lab.html"))


@app.get("/logistics", include_in_schema=False)
def logistics_page():
    return FileResponse(os.path.join(PAGES_DIR, "logistics.html"))


@app.get("/manager", include_in_schema=False)
def manager_page():
    return FileResponse(os.path.join(PAGES_DIR, "manager.html"))


# ---------- API Routes ----------


@app.post("/api/seed")
def api_seed():
    conn = get_connection()
    try:
        seed_sample_data(conn)
        state = recalculate_ai(conn, create_recommendation=True)
        conn.commit()
        return {"ok": True, "message": "Sample data loaded.", "state": state}
    finally:
        conn.close()


@app.get("/api/readings")
def api_get_readings():
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM readings ORDER BY id DESC LIMIT 5"
        ).fetchall()
        equip_rows = conn.execute("SELECT name, total_hours FROM equipment").fetchall()
        equipment_hours = {r["name"]: float(r["total_hours"]) for r in equip_rows}
        return {
            "entries": [dict(r) for r in rows],
            "equipment_hours": equipment_hours,
        }
    finally:
        conn.close()


@app.post("/api/readings")
def api_create_reading(payload: ReadingIn):
    conn = get_connection()
    try:
        ts = now_iso()
        cur = conn.execute(
            """
            INSERT INTO readings (
                ph, temperature, biogas_flow, ch4, h2s, feed_rate,
                straw_pct, dung_pct, algae_pct,
                blower_hours, compressor_hours, feed_pump_hours, mixer_hours, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.ph,
                payload.temperature,
                payload.biogas_flow,
                payload.ch4,
                payload.h2s,
                payload.feed_rate,
                payload.straw_pct,
                payload.dung_pct,
                payload.algae_pct,
                payload.blower_hours,
                payload.compressor_hours,
                payload.feed_pump_hours,
                payload.mixer_hours,
                ts,
            ),
        )
        sync_equipment_hours(
            conn,
            payload.blower_hours,
            payload.compressor_hours,
            payload.feed_pump_hours,
            payload.mixer_hours,
        )
        state = recalculate_ai(conn, create_recommendation=True)
        conn.commit()
        return {"ok": True, "id": cur.lastrowid, "state": state}
    finally:
        conn.close()


@app.get("/api/lab")
def api_get_lab():
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT * FROM lab_results ORDER BY id DESC LIMIT 5"
        ).fetchall()
        return {"entries": [dict(r) for r in rows]}
    finally:
        conn.close()


@app.post("/api/lab")
def api_create_lab(payload: LabResultIn):
    conn = get_connection()
    try:
        ts = now_iso()
        cur = conn.execute(
            """
            INSERT INTO lab_results (
                sample_type, sample_date, vfa, lipid, bmp, cn_ratio, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.sample_type,
                payload.sample_date,
                payload.vfa,
                payload.lipid,
                payload.bmp,
                payload.cn_ratio,
                payload.notes.strip(),
                ts,
            ),
        )
        state = recalculate_ai(conn, create_recommendation=True)
        conn.commit()
        return {"ok": True, "id": cur.lastrowid, "state": state}
    finally:
        conn.close()


@app.get("/api/logistics")
def api_get_logistics():
    conn = get_connection()
    try:
        stock_rows = conn.execute(
            "SELECT material, tonnes, updated_at FROM stock ORDER BY material ASC"
        ).fetchall()
        delivery_rows = conn.execute(
            "SELECT * FROM deliveries ORDER BY id DESC LIMIT 5"
        ).fetchall()
        stock_map = {r["material"]: float(r["tonnes"]) for r in stock_rows}
        return {
            "stock": stock_map,
            "stock_rows": [dict(r) for r in stock_rows],
            "entries": [dict(r) for r in delivery_rows],
        }
    finally:
        conn.close()


@app.post("/api/stock")
def api_update_stock(payload: StockUpdateIn):
    conn = get_connection()
    try:
        ts = now_iso()
        for mat, val in (
            ("straw", payload.straw),
            ("dung", payload.dung),
            ("algae", payload.algae),
        ):
            conn.execute(
                """
                INSERT INTO stock (material, tonnes, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(material) DO UPDATE SET tonnes = excluded.tonnes, updated_at = excluded.updated_at
                """,
                (mat, val, ts),
            )
        state = recalculate_ai(conn, create_recommendation=True)
        conn.commit()
        return {"ok": True, "state": state}
    finally:
        conn.close()


@app.post("/api/deliveries")
def api_create_delivery(payload: DeliveryIn):
    conn = get_connection()
    try:
        ts = now_iso()
        cur = conn.execute(
            """
            INSERT INTO deliveries (supplier, material, quantity, delivery_date, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                payload.supplier.strip(),
                payload.material,
                payload.quantity,
                payload.delivery_date,
                ts,
            ),
        )
        conn.execute(
            """
            INSERT INTO stock (material, tonnes, updated_at) VALUES (?, ?, ?)
            ON CONFLICT(material) DO UPDATE SET tonnes = stock.tonnes + excluded.tonnes, updated_at = excluded.updated_at
            """,
            (payload.material, payload.quantity, ts),
        )
        state = recalculate_ai(conn, create_recommendation=True)
        conn.commit()
        return {"ok": True, "id": cur.lastrowid, "state": state}
    finally:
        conn.close()


@app.get("/api/dashboard")
def api_dashboard():
    conn = get_connection()
    try:
        state = compute_plant_state(conn)
        recs = conn.execute(
            "SELECT * FROM recommendations ORDER BY id DESC LIMIT 10"
        ).fetchall()
        rec_list = [dict(r) for r in recs]
        latest_pending = next((r for r in rec_list if r["status"] == "pending"), None)
        latest_rec = latest_pending or (rec_list[0] if rec_list else None)
        notifications = [
            r for r in rec_list if r["status"] == "auto-applied"
        ][:5]
        return {
            **state,
            "latest_recommendation": latest_rec,
            "recommendations": rec_list,
            "notifications": notifications,
        }
    finally:
        conn.close()


@app.post("/api/recommendations/{rec_id}/approve")
def api_approve_recommendation(rec_id: int):
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM recommendations WHERE id = ?", (rec_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Recommendation not found")
        if row["status"] != "pending":
            raise HTTPException(
                status_code=400, detail=f"Recommendation already {row['status']}"
            )
        ts = now_iso()
        conn.execute(
            "UPDATE recommendations SET status = 'approved' WHERE id = ?", (rec_id,)
        )
        conn.execute(
            "UPDATE settings SET current_feed_setpoint = ?, updated_at = ? WHERE id = 1",
            (float(row["proposed_feed_setpoint"]), ts),
        )
        conn.commit()
        return {"ok": True, "status": "approved", "feed_setpoint": float(row["proposed_feed_setpoint"])}
    finally:
        conn.close()


@app.post("/api/recommendations/{rec_id}/reject")
def api_reject_recommendation(rec_id: int):
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT * FROM recommendations WHERE id = ?", (rec_id,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Recommendation not found")
        if row["status"] != "pending":
            raise HTTPException(
                status_code=400, detail=f"Recommendation already {row['status']}"
            )
        conn.execute(
            "UPDATE recommendations SET status = 'rejected' WHERE id = ?", (rec_id,)
        )
        conn.commit()
        return {"ok": True, "status": "rejected"}
    finally:
        conn.close()


@app.post("/api/settings/mode")
def api_set_mode(payload: ModeIn):
    conn = get_connection()
    try:
        ts = now_iso()
        conn.execute(
            "UPDATE settings SET mode = ?, updated_at = ? WHERE id = 1",
            (payload.mode, ts),
        )
        conn.commit()
        return {"ok": True, "mode": payload.mode}
    finally:
        conn.close()


@app.post("/api/equipment/{name}/service")
def api_service_equipment(name: str):
    if name not in EQUIPMENT_LIMITS:
        raise HTTPException(status_code=404, detail="Equipment not found")
    conn = get_connection()
    try:
        row = conn.execute(
            "SELECT total_hours FROM equipment WHERE name = ?", (name,)
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Equipment not found")
        ts = now_iso()
        conn.execute(
            """
            UPDATE equipment
            SET last_service_hours = total_hours, last_serviced_at = ?
            WHERE name = ?
            """,
            (ts, name),
        )
        conn.commit()
        return {"ok": True, "name": name, "serviced_at": ts}
    finally:
        conn.close()
