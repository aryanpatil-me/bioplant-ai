# BioPlant AI

Prototype web app for an AI-controlled biogas plant built with FastAPI, SQLite, and plain HTML/JavaScript.

## Local Run Instructions

1. Create and activate a virtual environment (optional):
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .venv\Scripts\Activate.ps1
   # macOS/Linux:
   source .venv/bin/activate
   ```

2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```

3. Start the app:
   ```bash
   uvicorn main:app --host 0.0.0.0 --port 8000
   ```

4. Open in your browser:
   - Home: http://127.0.0.1:8000/
   - Operator: http://127.0.0.1:8000/operator
   - Lab: http://127.0.0.1:8000/lab
   - Logistics: http://127.0.0.1:8000/logistics
   - Manager: http://127.0.0.1:8000/manager

If the SQLite database is empty on startup, sample seed data is inserted automatically.

## Render Deployment

- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `uvicorn main:app --host 0.0.0.0 --port $PORT`

## Tests

```bash
python -m unittest test_app.py -v
```
