# BioPlant AI

BioPlant AI is a prototype control and decision-support system for a biogas plant that turns rice straw, cow dung and microalgae into compressed biogas (CBG) and organic manure. Four web screens share one database. Three screens collect data (operator, lab, logistics). The fourth (plant manager) shows the plant flow, all collected data, an AI suggestion, the AI mode and equipment maintenance.

> Note: The AI in this version uses rule-based formulas, not a trained machine-learning model, and sensor values are typed in by hand instead of coming from real sensors. The design shows how the full system would work.

- Live demo: [BioPlant AI](https://bioplant-ai.onrender.com/)
- Team: PowerSoul
  - Aryan Patil
  - Sumit Kumar Sahu
  - Vipul Mahilange

## 1. The problem

Rice straw is often burnt in fields, causing air pollution. Biogas plants lose output when feed is unbalanced (too much nitrogen, too much oil, or acids building up). Operators, lab staff and suppliers each hold part of the picture, and the manager has no single view.

## 2. What this prototype does

1. Staff enter data on their own screens (operator, lab and logistics).
2. Everything is stored in one SQLite database.
3. The AI logic works out feed balance, expected gas output, risks and a suggestion after each new entry.
4. The manager sees it all on one screen and decides whether to approve, reject or automate feed changes.

## 3. Screens

| Screen | URL | Who uses it | What they do |
| --- | --- | --- | --- |
| Home | `/` | Any user | Opens the Operator, Lab, Logistics and Manager screens, and has the Seed Sample Data button. |
| Operator | `/operator` | Plant operator | Enters pH, temperature (C), biogas flow (m3/h), CH4 (%), H2S (ppm), feed rate (t/day), feed split (straw/dung/algae %) and running hours for blower, compressor, feed pump and mixer, and sees the last 5 entries. |
| Lab | `/lab` | Lab technician | Enters sample type (digestate, straw, dung or algae), date, VFA (mg/L), lipid (%), BMP (L CH4/kg VS), C/N ratio and notes, and sees the last 5 entries. |
| Logistics | `/logistics` | Logistics staff | Updates current stock (tonnes) for straw, dung and algae, logs new deliveries (supplier, material, quantity in tonnes, date) which add to stock, and sees current stock and the last 5 deliveries. |
| Manager | `/manager` | Plant manager | Views the clickable plant flow diagram (click any box to see its readings table), the Operator, Lab and Logistics tables, the AI suggestion, the AI mode switch and the equipment maintenance table (with Mark serviced buttons), and approves or rejects pending suggestions. |

## 4. How the AI logic works

The formulas implemented in `ai.py` run after every new operator, lab or logistics submission:

- **Feed shares:** `s = straw_pct / 100`, `d = dung_pct / 100`, `a = algae_pct / 100`.
- **C/N ratio:** `(s*40 + d*35 + a*48) / (s*0.6 + d*1.5 + a*7.5)`. Target range is `20` to `30`.
- **Methane yield (L per kg volatile solids):** `(s*200 + d*180 + a*330) * synergy`. `synergy` is `1.1` when C/N is in the `20` to `30` range, drops by `0.02` per unit outside it, with a minimum of `0.6`.
- **CBG per day (kg):** `feed_rate * 80 * methane_yield / 1000 * 0.717 * 0.97`.
- **Risks:**
  - **Ammonia:** Alarm when algae > `25%` or C/N < `20` (Watch when algae >= `18%` or C/N < `21.5`).
  - **Lipid / Scum:** Alarm when straw > `60%` (Watch when straw >= `50%` or latest lab lipid > `10%`).
  - **Acidification:** Alarm when pH < `7.0` or latest lab VFA > `2000` mg/L (Watch when pH < `7.15` or VFA > `1500` mg/L).
- **Critical pH alarm:** If pH < `6.5`, the AI flags critical acidification and states that the PLC would stop the feed pump.
- **Stock alert:** Days of cover for each feedstock is `stock_tonnes / (feed_rate * share)`. Any feedstock under `7` days triggers a low-stock Watch (`< 3` days is Alarm).
- **Maintenance limits (hours since service):** Blower `2000`, Compressor `1500`, Feed pump `3000`, Mixer `3000`. Normal below `80%`, Watch at `80%` to `100%`, Alarm above `100%`.

These coefficients are simplified and illustrative, and a real plant would calibrate them with lab tests (BMP) and pilot data.

### AI suggestion format

Rules are checked in priority order (critical pH, high acid, ammonia risk, scum risk, mild acid, high C/N, low stock, optimal). Each suggestion block displays:

- **Problem:** What is going wrong, with the actual current numbers.
- **Reason:** Why this matters to digester stability and gas output.
- **Suggestion:** What feed or feedstock change to make, and the proposed feed setpoint.

If no rule triggers a problem, the block displays: `No action needed. All readings are within limits.`

## 5. AI modes

| Mode | Behaviour |
| --- | --- |
| Advisory | Every new suggestion waits in `pending` status until the manager clicks Approve or Reject. |
| Semi-auto | Feed changes of 10% or less are applied automatically (`auto-applied`); larger changes wait in `pending` status for manager approval. |
| Auto | All suggestions are applied automatically (`auto-applied`) and update the feed setpoint immediately. |

In a real plant, a PLC with fixed safety limits would stay in control in every mode and the AI would only advise within those limits.

## 6. Technology

- **Language:** Python 3
- **Backend framework:** FastAPI (with Pydantic validation and Uvicorn ASGI server)
- **Database:** SQLite (`bioplant.db`, accessed via Python's built-in `sqlite3`)
- **Frontend:** Five plain HTML pages (`index.html`, `operator.html`, `lab.html`, `logistics.html`, `manager.html`) with vanilla JavaScript and CSS

## 7. Run it on your computer (Windows)

1. Install Python 3 (3.11 or newer).
2. Open PowerShell in the project folder.
3. Install the required packages:
   ```powershell
   pip install -r requirements.txt
   ```
4. Start the app:
   ```powershell
   python -m uvicorn main:app --port 8000
   ```
5. Open `http://127.0.0.1:8000` in your browser.
6. Click **Seed Sample Data** on the home page to load sample records (an empty database also seeds automatically on first startup).

## 8. Suggested test story

1. Open `http://127.0.0.1:8000` and click **Seed Sample Data**. On `/manager`, notice the seeded state already has low pH (`6.92`), high lab VFA (`2150 mg/L`), low dung cover (`5.0` days), and an overdue Mixer (`3120 / 3000` hrs).
2. To test a balanced recipe, first clear the seeded VFA and dung stock alerts: on `/lab`, enter a digestate sample with VFA `1200` mg/L, lipid `3.8%`, BMP `215`, C/N `24.5`; on `/logistics`, set dung stock to `80` tonnes; on `/manager`, approve or reject any remaining pending suggestion from seeding. Then on `/operator`, enter pH `7.2` with feed split `50 / 35 / 15` (and current equipment hours). On `/manager`, the Blend tank shows C/N `20.23` (about `20.2`) and the AI suggestion shows `No action needed. All readings are within limits.`
3. On `/operator`, enter feed split `20 / 20 / 60` (keeping pH `7.2`). On `/manager`, C/N drops to `8.9`, the Blend tank and Algae pond boxes show status markers, and the AI suggestion reports high ammonia risk and suggests reducing algae and trimming feed by `10%`.
4. On `/operator`, enter pH `6.4` with feed split `50 / 40 / 10`. On `/manager`, the Digester box shows an Alarm marker and the AI suggestion states that pH is below `6.5` and `PLC would stop the feed pump.`
5. Switch modes on `/manager` using the radio buttons (`Advisory`, `Semi-auto`, `Auto`) and re-submit readings on `/operator`: in `Advisory`, every new suggestion shows Approve and Reject buttons; in `Semi-auto`, the `-10%` ammonia suggestion (`20 / 20 / 60`) shows `Applied automatically` while the `-25%` critical pH suggestion (`6.4`) waits for approval; in `Auto`, all new suggestions show `Applied automatically`.

## 9. Limitations

- Rule-based logic, not machine learning.
- Manual data entry instead of live sensors and a PLC.
- No login, authentication or user role enforcement.
- Yield, C/N and risk thresholds are illustrative numbers for a prototype.

## 10. Future work

- Connect real plant sensors through a PLC and gateway (Modbus / MQTT).
- Replace static rules with soft sensors and a digital twin calibrated on lab BMP tests and pilot data.
- Add algae species and lipid-versus-biogas optimisation models.
- Add login, user roles and permanent database storage.
- Add predictive maintenance using vibration and motor-current data.

## 11. Project structure

```text
.
├── main.py              # FastAPI app, HTML page routes, JSON APIs and startup auto-seeding
├── db.py                # SQLite schema setup, equipment hour sync and sample seed data
├── ai.py                # Rule-based AI calculations, risk levels, stock cover and recommendations
├── requirements.txt     # Python package dependencies
├── README.md            # Project documentation and local run instructions
├── test_app.py          # Automated unit and API tests
├── .gitignore           # Excludes virtual environments, cache folders and SQLite .db files
├── pages/
│   ├── index.html       # Home screen with links to all stations and Seed Sample Data button
│   ├── operator.html    # Operator data entry form and last 5 readings table
│   ├── lab.html         # Lab sample entry form and last 5 lab results table
│   ├── logistics.html   # Feedstock stock update, delivery entry and recent deliveries table
│   └── manager.html     # Full-width manager dashboard with clickable flow diagram, tables, AI block and maintenance
└── static/
    ├── app.js           # Shared fetch helper, HTML escaping and status label rendering
    └── styles.css       # Plain control-room layout and muted status styling
```
