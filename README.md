# ⚡ Rail Health Engine

> **Predictive Payment-Rail Scoring & Autonomous Routing** — a real-time system that monitors multiple payment banks via live UPI transactions, scores their health using a LightGBM ML model, and autonomously routes payments to the healthiest rail.

---

## 🧠 What This Does

Traditional payment routing is **round-robin**: it distributes traffic evenly even if one bank is degrading. This engine does the opposite:

1. **Continuously hits** each bank (A, B, C) with real Razorpay UPI test-mode orders
2. **Measures** live success rate, latency, and timeout rate per rail over a rolling 60-second window
3. **Scores** each rail (0–1) using a trained LightGBM model: `Healthy`, `Degrading`, or `Unhealthy`
4. **Routes** every new payment to the highest-scoring healthy rail
5. **Explains** every major routing shift in plain English using the Gemini Flash LLM
6. **Visualises** everything on a live browser dashboard — no build step

In a simulated outage scenario, this system achieved **+79 percentage points** improvement in success rate vs round-robin (87.5% vs 40.3%).

---

## 📐 Architecture

```
┌─────────────────────────────────────────────────────────┐
│                    dashboard.html                       │
│   (Single static file — polls REST APIs every 1s)      │
└────────────────────┬────────────────────────────────────┘
                     │ HTTP
                     ▼
┌──────────────────────────────────────────────────────────┐
│             Orchestrator  :8000  (FastAPI)               │
│                                                          │
│  • /health-scores     — per-rail LightGBM scores         │
│  • /route-payment     — pick best bank, run payment      │
│  • /routing-log       — last 100 routing decisions       │
│  • /agent-log         — Gemini plain-English summaries   │
│  • /admin/reset       — clear all telemetry              │
│                                                          │
│  ┌───────────────┐  ┌──────────────┐  ┌──────────────┐  │
│  │ telemetry.py  │  │health_model  │  │   agent.py   │  │
│  │ Rolling 60s   │  │ LightGBM pkl │  │ Gemini Flash │  │
│  │ feature store │  │ 3-class clf  │  │ explanations │  │
│  └───────────────┘  └──────────────┘  └──────────────┘  │
└──────────────────────────┬───────────────────────────────┘
                           │ HTTP
                           ▼
┌──────────────────────────────────────────────────────────┐
│         Bank Simulator  :8001  (FastAPI)                 │
│                                                          │
│  • /pay/{bank_id}         — real Razorpay test order     │
│  • /admin/degrade/{id}    — inject failure/latency       │
│  • /admin/reset           — restore healthy baseline     │
│  • /admin/status          — view current rates           │
└──────────────────────────┬───────────────────────────────┘
                           │ HTTPS
                           ▼
                  api.razorpay.com  (UPI Test Mode)
```

---

## 📁 Project Structure

```
rail-health-engine/
├── bank_simulator/
│   ├── main.py               # FastAPI: real Razorpay orders, admin controls
│   └── __init__.py
│
├── orchestrator/
│   ├── main.py               # FastAPI: scoring, routing, CORS, endpoints
│   ├── agent.py              # Gemini Flash integration for explanations
│   ├── telemetry.py          # In-memory rolling-window feature store
│   ├── traffic_generator.py  # Background probing loop per bank
│   └── test_telemetry.py
│
├── models/
│   ├── health_model.py       # predict_health(), classify_health()
│   ├── train_model.py        # Synthetic data generation + LightGBM training
│   ├── health_model.pkl      # Trained model artifact
│   └── test_health_model.py
│
├── dashboard.html            # Live browser monitor (no build step)
├── demo_scenario.py          # End-to-end scripted outage demo
├── requirements.txt
├── .env.example
└── .gitignore
```

---

## 🚀 Quick Start

### 1. Prerequisites

- Python 3.10+
- Razorpay test-mode account (free): [dashboard.razorpay.com](https://dashboard.razorpay.com)
- Google AI Studio API key (free): [aistudio.google.com](https://aistudio.google.com)

### 2. Clone & create virtual environment

```powershell
git clone <repo-url>
cd rail-health-engine

python -m venv .venv
.\.venv\Scripts\Activate.ps1        # Windows PowerShell
# source .venv/bin/activate         # macOS / Linux
```

> If PowerShell blocks activation: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`

### 3. Install dependencies

```powershell
pip install -r requirements.txt
```

### 4. Configure environment variables

Copy `.env.example` to `.env` and fill in your keys:

```powershell
Copy-Item .env.example .env
```

```ini
# .env
RAZORPAY_KEY_ID=rzp_test_xxxxxxxxxxxx
RAZORPAY_KEY_SECRET=xxxxxxxxxxxxxxxxxxxxxxxx
GEMINI_API_KEY=AIzaSy...
```

### 5. Train the model (first time only)

```powershell
.\.venv\Scripts\python.exe -m models.train_model
```

Generates `models/health_model.pkl` (~750 KB LightGBM classifier).

---

## ▶️ Running the System

Open **two separate terminals** (both with the venv activated).

**Terminal 1 — Bank Simulator (port 8001):**
```powershell
.\.venv\Scripts\python.exe -m uvicorn bank_simulator.main:app --host 0.0.0.0 --port 8001 --reload
```

**Terminal 2 — Orchestrator (port 8000):**
```powershell
.\.venv\Scripts\python.exe -m uvicorn orchestrator.main:app --host 0.0.0.0 --port 8000 --reload
```

**Open the dashboard** — double-click `dashboard.html` or:
```powershell
Start-Process ".\dashboard.html"
```

---

## 🖥️ Live Dashboard

`dashboard.html` is a **single static file** — open directly in a browser with no server or build step needed.

| Section | Description |
|---|---|
| **Bank Cards (A / B / C)** | Health score (0–1.000), status badge, animated progress bar. Updates every 1s. |
| **Active Route Indicator** | Healthiest bank highlighted with glowing blue border + `⚡ Active Route` pill |
| **Traffic Distribution Bar** | 3-way horizontal bar showing live % of payments routed to each bank |
| **Decision Stream Table** | Every routed transaction: timestamp, bank, routing reason, outcome |
| **Gemini AI Explanations** | Plain-English incident summaries generated when health shifts occur |

### Dashboard Controls

| Button | Action |
|---|---|
| `⏸ Auto-Routing ON` | Toggle the autonomous 1.5s payment loop on/off |
| `💥 Degrade Bank B` | Inject 90% failure + 1800ms latency onto Bank B for a live demo |
| `🔄 Reset All` | Restore all banks to healthy baseline and clear telemetry |

---

## 🔌 API Reference

### Orchestrator (`:8000`)

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health-scores` | Current health score + label for all three banks |
| `POST` | `/route-payment` | Route one payment to best bank, returns full result |
| `GET` | `/routing-log` | Last 100 routing decisions (JSON array) |
| `GET` | `/agent-log` | Gemini plain-English explanations (JSON array) |
| `POST` | `/admin/reset` | Clear all in-memory telemetry |
| `GET` | `/docs` | Interactive Swagger UI |

### Bank Simulator (`:8001`)

| Method | Endpoint | Body | Description |
|---|---|---|---|
| `POST` | `/pay/{bank_id}` | — | Create a real Razorpay UPI order, measure latency |
| `POST` | `/admin/degrade/{bank_id}` | `{"success_rate": 0.1, "latency_ms": 1800, "timeout_rate": 0.3}` | Inject degradation |
| `POST` | `/admin/reset` | — | Reset all banks to healthy baseline |
| `GET` | `/admin/status` | — | View current rates for all banks |
| `GET` | `/docs` | — | Interactive Swagger UI |

---

## 🧪 End-to-End Demo Script

`demo_scenario.py` runs a full scripted outage demo:

```powershell
.\.venv\Scripts\python.exe demo_scenario.py
```

**Scenario:**
1. Warm up all three banks with baseline healthy traffic
2. Degrade Bank B (90% failure, 1800ms latency, 30% timeout)
3. Compare AI routing vs round-robin success rate during the outage
4. Restore Bank B and confirm recovery

**Expected output:**
```
Phase 1: Warming up all three banks (healthy baseline)...
Phase 2: Degrading Bank B — simulating outage...
Phase 3: Routing comparison (AI vs Round-Robin)...

AI Routing Success Rate:      87.5%
Round-Robin Success Rate:     40.3%
Lift over round-robin:        +79.0 pp
```

---

## 🔬 How the ML Model Works

The LightGBM model is a 3-class classifier trained on 30,000 synthetic samples with realistic noise (~97% held-out accuracy).

**Input features** (rolling 60-second window per bank):

| Feature | Description |
|---|---|
| `success_rate` | Fraction of payments that succeeded |
| `avg_latency_ms` | Mean payment response time |
| `p95_latency_ms` | 95th-percentile latency |
| `timeout_rate` | Fraction of timed-out payments |
| `failure_rate` | Fraction of failed payments |
| `sample_count` | Number of recent transactions in window |

**Output classes:**

| Class | Label | Score Range |
|---|---|---|
| 0 | Healthy | > 0.75 |
| 1 | Degrading | 0.40 – 0.75 |
| 2 | Unhealthy | ≤ 0.40 |

---

## 🤖 AI Explanations (Gemini Flash)

When a routing shift occurs, `orchestrator/agent.py` calls **Gemini 3.6 Flash** to generate a one-sentence operator-readable summary, e.g.:

> *"Traffic was shifted from Bank B to Bank A after Bank B's success rate dropped to 10% and average latency spiked to 1.8s, indicating a live outage on that rail."*

These appear live in the dashboard's **AI Incident Explanations** panel.

Set `GEMINI_API_KEY` in `.env`. Endpoint used:
```
https://generativelanguage.googleapis.com/v1beta/models/gemini-3.6-flash:generateContent
```

---

## ⚙️ Key Design Decisions

| Decision | Rationale |
|---|---|
| No database | Pure in-memory — zero infrastructure to set up for a demo |
| Razorpay UPI test mode | Real API roundtrips = authentic network latency measurement |
| LightGBM | Fast, low-memory gradient boosting — scores in <1ms |
| Rolling 60s window | Responsive to sudden outages without over-reacting to noise |
| 100ms min API call interval | Stays within Razorpay rate limits during burst traffic |
| Single-file dashboard | Open directly from `file://` — no separate static server needed |
| CORS `*` on orchestrator | Allows browser `file://` origin to reach localhost:8000 |

---

## 🛠️ Troubleshooting

**SSL errors on Windows (`SSLCertVerificationError`)**
Already handled in `bank_simulator/main.py` and `orchestrator/agent.py` via:
```python
import truststore
truststore.inject_into_ssl()
```
If you see SSL errors, ensure `truststore` is installed: `pip install truststore`

**Dashboard shows `OFFLINE`**
- Confirm both uvicorn services are running on ports 8000 and 8001
- Check `.env` has correct credentials

**Razorpay 401 / 403 errors**
- Confirm `RAZORPAY_KEY_ID` starts with `rzp_test_` (test mode keys only)
- Verify key/secret pair in your [Razorpay Dashboard](https://dashboard.razorpay.com/app/keys)

**Gemini returns 404**
- Use exactly `gemini-3.6-flash` as the model name — other versions may not be available on free tier

---

## 📦 Dependencies

| Package | Purpose |
|---|---|
| `fastapi` | Web framework for both services |
| `uvicorn` | ASGI server |
| `pydantic` | Request/response schema validation |
| `numpy <2` | Numerics (LightGBM Windows compat) |
| `pandas` | Feature computation |
| `scipy <1.14` | SciPy Windows compat pin |
| `scikit-learn <1.6` | Sklearn Windows compat pin |
| `lightgbm ==4.5.0` | ML health scoring model |
| `razorpay` | Razorpay Python SDK |
| `python-dotenv` | `.env` file loading |
| `requests` | HTTP client (inter-service calls) |
| `truststore` | Windows system SSL certificate store |

---

## 📄 License

MIT — built as a hackathon prototype.
