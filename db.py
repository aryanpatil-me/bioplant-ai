from __future__ import annotations

import os
import sqlite3
from datetime import date, datetime, timedelta

DB_PATH = os.environ.get("BIOPLANT_DB_PATH", os.path.join(os.path.dirname(__file__), "bioplant.db"))

EQUIPMENT_LIMITS = {
    "Blower": 2000.0,
    "Compressor": 1500.0,
    "Feed pump": 3000.0,
    "Mixer": 3000.0,
}

MATERIALS = ("straw", "dung", "algae")


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_connection(db_path: str | None = None) -> sqlite3.Connection:
    path = db_path or DB_PATH
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: str | None = None) -> None:
    conn = get_connection(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ph REAL NOT NULL,
                temperature REAL NOT NULL,
                biogas_flow REAL NOT NULL,
                ch4 REAL NOT NULL,
                h2s REAL NOT NULL,
                feed_rate REAL NOT NULL,
                straw_pct REAL NOT NULL,
                dung_pct REAL NOT NULL,
                algae_pct REAL NOT NULL,
                blower_hours REAL NOT NULL,
                compressor_hours REAL NOT NULL,
                feed_pump_hours REAL NOT NULL,
                mixer_hours REAL NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS lab_results (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sample_type TEXT NOT NULL,
                sample_date TEXT NOT NULL,
                vfa REAL NOT NULL,
                lipid REAL NOT NULL,
                bmp REAL NOT NULL,
                cn_ratio REAL NOT NULL,
                notes TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS stock (
                material TEXT PRIMARY KEY,
                tonnes REAL NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS deliveries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                supplier TEXT NOT NULL,
                material TEXT NOT NULL,
                quantity REAL NOT NULL,
                delivery_date TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS equipment (
                name TEXT PRIMARY KEY,
                total_hours REAL NOT NULL,
                last_service_hours REAL NOT NULL,
                service_limit REAL NOT NULL,
                last_serviced_at TEXT
            );

            CREATE TABLE IF NOT EXISTS settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                mode TEXT NOT NULL,
                current_feed_setpoint REAL NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS recommendations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                status TEXT NOT NULL,
                time TEXT NOT NULL,
                feed_change_pct REAL NOT NULL DEFAULT 0,
                proposed_feed_setpoint REAL NOT NULL DEFAULT 0,
                reason_code TEXT DEFAULT ''
            );
            """
        )
        ensure_defaults(conn)
        conn.commit()
    finally:
        conn.close()


def ensure_defaults(conn: sqlite3.Connection) -> None:
    ts = now_iso()
    conn.execute(
        """
        INSERT OR IGNORE INTO settings (id, mode, current_feed_setpoint, updated_at)
        VALUES (1, 'Advisory', 20.0, ?)
        """,
        (ts,),
    )
    for material in MATERIALS:
        conn.execute(
            """
            INSERT OR IGNORE INTO stock (material, tonnes, updated_at)
            VALUES (?, 0.0, ?)
            """,
            (material, ts),
        )
    for name, limit in EQUIPMENT_LIMITS.items():
        conn.execute(
            """
            INSERT OR IGNORE INTO equipment (name, total_hours, last_service_hours, service_limit, last_serviced_at)
            VALUES (?, 0.0, 0.0, ?, ?)
            """,
            (name, limit, ts),
        )


def sync_equipment_hours(
    conn: sqlite3.Connection,
    blower_hours: float,
    compressor_hours: float,
    feed_pump_hours: float,
    mixer_hours: float,
) -> None:
    mapping = {
        "Blower": blower_hours,
        "Compressor": compressor_hours,
        "Feed pump": feed_pump_hours,
        "Mixer": mixer_hours,
    }
    for name, hours in mapping.items():
        row = conn.execute(
            "SELECT last_service_hours FROM equipment WHERE name = ?", (name,)
        ).fetchone()
        if row is None:
            conn.execute(
                """
                INSERT INTO equipment (name, total_hours, last_service_hours, service_limit, last_serviced_at)
                VALUES (?, ?, 0.0, ?, ?)
                """,
                (name, hours, EQUIPMENT_LIMITS[name], now_iso()),
            )
        else:
            last_srv = float(row["last_service_hours"])
            if hours < last_srv:
                last_srv = 0.0
            conn.execute(
                "UPDATE equipment SET total_hours = ?, last_service_hours = ? WHERE name = ?",
                (hours, last_srv, name),
            )


def seed_sample_data(conn: sqlite3.Connection) -> None:
    """Reset tables and populate realistic sample data for BioPlant AI."""
    conn.executescript(
        """
        DELETE FROM readings;
        DELETE FROM lab_results;
        DELETE FROM deliveries;
        DELETE FROM recommendations;
        DELETE FROM stock;
        DELETE FROM equipment;
        DELETE FROM settings;
        """
    )

    now = datetime.now()
    today = date.today()

    def ts_ago(hours: int) -> str:
        return (now - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")

    def day_ago(days: int) -> str:
        return (today - timedelta(days=days)).isoformat()

    # Settings: Advisory mode, 22.0 t/day feed setpoint
    conn.execute(
        """
        INSERT INTO settings (id, mode, current_feed_setpoint, updated_at)
        VALUES (1, 'Advisory', 22.0, ?)
        """,
        (ts_ago(1),),
    )

    # Stock: straw ample, dung low (<7 days cover at 22 * 40% = 8.8 t/day), algae ample
    sample_stock = [
        ("straw", 125.0, ts_ago(2)),
        ("dung", 44.0, ts_ago(2)),
        ("algae", 28.0, ts_ago(2)),
    ]
    conn.executemany(
        "INSERT INTO stock (material, tonnes, updated_at) VALUES (?, ?, ?)",
        sample_stock,
    )

    # Deliveries
    sample_deliveries = [
        ("GreenField Agro", "straw", 45.0, day_ago(6), ts_ago(144)),
        ("Narmada Dairy Co-op", "dung", 30.0, day_ago(4), ts_ago(96)),
        ("BioAlgae Tech", "algae", 12.0, day_ago(3), ts_ago(72)),
        ("Kisan Straw Supply", "straw", 50.0, day_ago(1), ts_ago(24)),
        ("Narmada Dairy Co-op", "dung", 22.0, day_ago(0), ts_ago(4)),
    ]
    conn.executemany(
        """
        INSERT INTO deliveries (supplier, material, quantity, delivery_date, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        sample_deliveries,
    )

    # Operator readings (5 entries, latest shows mild acidification pH 6.92 to demonstrate AI recommendation)
    sample_readings = [
        (7.24, 38.0, 415.0, 62.0, 145.0, 20.0, 50.0, 40.0, 10.0, 1280.0, 1190.0, 2040.0, 2990.0, ts_ago(24)),
        (7.18, 38.2, 422.0, 61.8, 155.0, 21.0, 50.0, 40.0, 10.0, 1296.0, 1215.0, 2056.0, 3020.0, ts_ago(18)),
        (7.10, 38.4, 428.0, 61.0, 170.0, 22.0, 50.0, 40.0, 10.0, 1312.0, 1245.0, 2072.0, 3055.0, ts_ago(12)),
        (7.02, 38.5, 425.0, 60.4, 190.0, 22.0, 50.0, 40.0, 10.0, 1328.0, 1275.0, 2088.0, 3090.0, ts_ago(6)),
        (6.92, 38.6, 410.0, 59.6, 220.0, 22.0, 50.0, 40.0, 10.0, 1344.0, 1310.0, 2104.0, 3120.0, ts_ago(1)),
    ]
    conn.executemany(
        """
        INSERT INTO readings (
            ph, temperature, biogas_flow, ch4, h2s, feed_rate,
            straw_pct, dung_pct, algae_pct,
            blower_hours, compressor_hours, feed_pump_hours, mixer_hours, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        sample_readings,
    )

    # Equipment: hours match latest reading, with varied service states:
    # Blower: 1344/2000 (67.2% green), Compressor: 1310/1500 (87.3% amber),
    # Feed pump: 2104/3000 (70.1% green), Mixer: 3120/3000 (104% red)
    sample_equipment = [
        ("Blower", 1344.0, 0.0, 2000.0, day_ago(55)),
        ("Compressor", 1310.0, 0.0, 1500.0, day_ago(54)),
        ("Feed pump", 2104.0, 0.0, 3000.0, day_ago(88)),
        ("Mixer", 3120.0, 0.0, 3000.0, day_ago(130)),
    ]
    conn.executemany(
        """
        INSERT INTO equipment (name, total_hours, last_service_hours, service_limit, last_serviced_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        sample_equipment,
    )

    # Lab results (5 entries)
    sample_labs = [
        ("straw", day_ago(5), 420.0, 2.1, 205.0, 62.0, "Dry paddy straw batch #14", ts_ago(120)),
        ("dung", day_ago(4), 680.0, 3.4, 185.0, 23.0, "Fresh dairy slurry", ts_ago(96)),
        ("algae", day_ago(3), 510.0, 11.5, 335.0, 6.4, "High-protein microalgae paste", ts_ago(72)),
        ("digestate", day_ago(2), 1480.0, 4.0, 212.0, 23.8, "Digester #1 mid-week check", ts_ago(48)),
        ("digestate", day_ago(0), 2150.0, 4.4, 208.0, 23.4, "VFA trending above 2000 mg/L", ts_ago(2)),
    ]
    conn.executemany(
        """
        INSERT INTO lab_results (sample_type, sample_date, vfa, lipid, bmp, cn_ratio, notes, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        sample_labs,
    )
