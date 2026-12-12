import os
import tempfile
import unittest

from fastapi.testclient import TestClient

import db
import main


class BioPlantTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close()
        db.DB_PATH = self.tmp.name
        db.init_db(self.tmp.name)
        self.client = TestClient(main.app)

    def tearDown(self):
        if os.path.exists(self.tmp.name):
            os.remove(self.tmp.name)

    def test_html_pages_serve(self):
        for route in ("/", "/operator", "/lab", "/logistics", "/manager"):
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200, route)
            self.assertIn("BioPlant AI", res.text)
        self.assertEqual(self.client.get("/static/styles.css").status_code, 200)
        self.assertEqual(self.client.get("/static/app.js").status_code, 200)

    def test_seed_and_dashboard_calculations(self):
        res = self.client.post("/api/seed")
        self.assertEqual(res.status_code, 200)
        dash = self.client.get("/api/dashboard").json()

        # Latest seeded split: 50% straw, 40% dung, 10% algae -> C/N = 38.8 / 1.65 = 23.52
        self.assertAlmostEqual(dash["kpis"]["cn_ratio"], 23.52, places=2)
        self.assertTrue(dash["kpis"]["cn_in_range"])
        # Methane yield = (0.5*200 + 0.4*180 + 0.1*330) * 1.1 = 205 * 1.1 = 225.5
        self.assertAlmostEqual(dash["kpis"]["methane_yield"], 225.5, places=1)
        # CBG = 22 * 80 * 225.5 / 1000 * 0.717 * 0.97 = 275.98 -> 276.0
        self.assertAlmostEqual(dash["kpis"]["predicted_cbg_kg_day"], 276.0, places=1)
        # Acidification high (pH 6.92 < 7.0 & VFA 2150 > 2000)
        self.assertEqual(dash["risks"]["acidification"]["level"], "high")
        # Stock alert on dung (44 / 8.8 = 5.0 days < 7)
        self.assertTrue(any(s["material"] == "dung" for s in dash["stock_alerts"]))
        # Equipment statuses: Blower green, Compressor amber, Feed pump green, Mixer red
        eq_map = {e["name"]: e["status"] for e in dash["equipment"]}
        self.assertEqual(eq_map["Blower"], "green")
        self.assertEqual(eq_map["Compressor"], "amber")
        self.assertEqual(eq_map["Feed pump"], "green")
        self.assertEqual(eq_map["Mixer"], "red")

    def test_operator_validation_and_plc_alarm(self):
        # Invalid feed split sum != 100
        bad = {
            "ph": 7.0,
            "temperature": 38.0,
            "biogas_flow": 400.0,
            "ch4": 60.0,
            "h2s": 150.0,
            "feed_rate": 20.0,
            "straw_pct": 50.0,
            "dung_pct": 40.0,
            "algae_pct": 20.0,
            "blower_hours": 100.0,
            "compressor_hours": 100.0,
            "feed_pump_hours": 100.0,
            "mixer_hours": 100.0,
        }
        self.assertEqual(self.client.post("/api/readings", json=bad).status_code, 422)

        # Valid critical pH < 6.5 triggers PLC alarm
        good = {**bad, "algae_pct": 10.0, "ph": 6.3}
        res = self.client.post("/api/readings", json=good)
        self.assertEqual(res.status_code, 200)
        dash = self.client.get("/api/dashboard").json()
        self.assertTrue(dash["plc_alarm"])
        self.assertEqual(dash["plc_alarm_text"], "PLC would stop the feed pump.")
        self.assertEqual(dash["overall_status"], "red")

    def test_modes_and_approval_flow(self):
        self.client.post("/api/seed")
        # Advisory mode: recommendation is pending
        dash = self.client.get("/api/dashboard").json()
        rec = dash["latest_recommendation"]
        self.assertEqual(rec["status"], "pending")
        rec_id = rec["id"]

        # Approve updates feed setpoint
        app_res = self.client.post(f"/api/recommendations/{rec_id}/approve").json()
        self.assertEqual(app_res["status"], "approved")
        dash2 = self.client.get("/api/dashboard").json()
        self.assertAlmostEqual(dash2["current_feed_setpoint"], rec["proposed_feed_setpoint"])

        # Switch to Semi-auto: <= 10% change auto-applies, > 10% stays pending
        self.client.post("/api/settings/mode", json={"mode": "Semi-auto"})
        # Log normal lab VFA so acidification rule does not mask ammonia rule
        self.client.post(
            "/api/lab",
            json={
                "sample_type": "digestate",
                "sample_date": "2026-12-12",
                "vfa": 900.0,
                "lipid": 3.0,
                "bmp": 220.0,
                "cn_ratio": 24.0,
                "notes": "Normal VFA",
            },
        )
        # Trigger -10% (ammonia / low C/N: algae > 25%) -> auto-applied
        self.client.post(
            "/api/readings",
            json={
                "ph": 7.3,
                "temperature": 38.0,
                "biogas_flow": 400.0,
                "ch4": 60.0,
                "h2s": 120.0,
                "feed_rate": 20.0,
                "straw_pct": 30.0,
                "dung_pct": 40.0,
                "algae_pct": 30.0,
                "blower_hours": 100.0,
                "compressor_hours": 100.0,
                "feed_pump_hours": 100.0,
                "mixer_hours": 100.0,
            },
        )
        dash3 = self.client.get("/api/dashboard").json()
        self.assertEqual(dash3["recommendations"][0]["status"], "auto-applied")

        # Trigger -15% (pH 6.8 < 7.0) -> pending in Semi-auto
        self.client.post(
            "/api/readings",
            json={
                "ph": 6.8,
                "temperature": 38.0,
                "biogas_flow": 400.0,
                "ch4": 60.0,
                "h2s": 120.0,
                "feed_rate": 20.0,
                "straw_pct": 50.0,
                "dung_pct": 40.0,
                "algae_pct": 10.0,
                "blower_hours": 100.0,
                "compressor_hours": 100.0,
                "feed_pump_hours": 100.0,
                "mixer_hours": 100.0,
            },
        )
        dash4 = self.client.get("/api/dashboard").json()
        pending_rec = dash4["recommendations"][0]
        self.assertEqual(pending_rec["status"], "pending")
        rej = self.client.post(f"/api/recommendations/{pending_rec['id']}/reject").json()
        self.assertEqual(rej["status"], "rejected")

        # Switch to Auto -> -15% auto-applies
        self.client.post("/api/settings/mode", json={"mode": "Auto"})
        self.client.post(
            "/api/readings",
            json={
                "ph": 6.8,
                "temperature": 38.0,
                "biogas_flow": 400.0,
                "ch4": 60.0,
                "h2s": 120.0,
                "feed_rate": 20.0,
                "straw_pct": 50.0,
                "dung_pct": 40.0,
                "algae_pct": 10.0,
                "blower_hours": 100.0,
                "compressor_hours": 100.0,
                "feed_pump_hours": 100.0,
                "mixer_hours": 100.0,
            },
        )
        dash5 = self.client.get("/api/dashboard").json()
        self.assertEqual(dash5["recommendations"][0]["status"], "auto-applied")

    def test_lab_logistics_and_maintenance_service(self):
        self.client.post("/api/seed")

        # Lab entry
        lab_res = self.client.post(
            "/api/lab",
            json={
                "sample_type": "digestate",
                "sample_date": "2026-12-12",
                "vfa": 1100.0,
                "lipid": 3.5,
                "bmp": 220.0,
                "cn_ratio": 25.0,
                "notes": "Recovered VFA",
            },
        )
        self.assertEqual(lab_res.status_code, 200)
        self.assertEqual(len(self.client.get("/api/lab").json()["entries"]), 5)

        # Logistics delivery increments stock
        before = self.client.get("/api/logistics").json()["stock"]["dung"]
        del_res = self.client.post(
            "/api/deliveries",
            json={
                "supplier": "Test Dairy",
                "material": "dung",
                "quantity": 30.0,
                "delivery_date": "2026-12-12",
            },
        )
        self.assertEqual(del_res.status_code, 200)
        after = self.client.get("/api/logistics").json()["stock"]["dung"]
        self.assertAlmostEqual(after, before + 30.0)

        # Mark Mixer serviced resets hours_since_service to 0 (green)
        srv_res = self.client.post("/api/equipment/Mixer/service")
        self.assertEqual(srv_res.status_code, 200)
        dash = self.client.get("/api/dashboard").json()
        mixer = next(e for e in dash["equipment"] if e["name"] == "Mixer")
        self.assertEqual(mixer["hours_since_service"], 0.0)
        self.assertEqual(mixer["status"], "green")

    def test_startup_auto_seeds_only_when_empty(self):
        # Empty DB on lifespan startup should auto-seed
        with TestClient(main.app) as client:
            dash = client.get("/api/dashboard").json()
            self.assertTrue(dash["has_reading"])
            self.assertEqual(len(client.get("/api/readings").json()["entries"]), 5)

            # Submit a custom reading (pH 7.35), then restart lifespan and verify it is preserved
            client.post(
                "/api/readings",
                json={
                    "ph": 7.35,
                    "temperature": 38.0,
                    "biogas_flow": 450.0,
                    "ch4": 63.0,
                    "h2s": 110.0,
                    "feed_rate": 21.0,
                    "straw_pct": 50.0,
                    "dung_pct": 40.0,
                    "algae_pct": 10.0,
                    "blower_hours": 100.0,
                    "compressor_hours": 100.0,
                    "feed_pump_hours": 100.0,
                    "mixer_hours": 100.0,
                },
            )

        with TestClient(main.app) as client2:
            dash2 = client2.get("/api/dashboard").json()
            self.assertAlmostEqual(dash2["latest_reading"]["ph"], 7.35, places=2)


if __name__ == "__main__":
    unittest.main()
