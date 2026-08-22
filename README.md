# rail-health-engine

Lightweight hackathon prototype for payment-rail health scoring and routing.

Two FastAPI services share **in-memory storage only** (no Redis, PostgreSQL, or Docker):

- `bank_simulator` — Bank A / B / C payment attempts with degradable rates
- `orchestrator` — health scores and route decisions (calls the simulator over HTTP)

## Setup (virtual environment)

From the project root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

On macOS/Linux:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

If PowerShell blocks activation, run:

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

## Run

Use two terminals (venv activated in both).

Bank simulator (port 8001):

```powershell
python -m bank_simulator.main
```

Or:

```powershell
uvicorn bank_simulator.main:app --reload --port 8001
```

Orchestrator (port 8000):

```powershell
uvicorn orchestrator.main:app --reload --port 8000
```

Open docs at:

- http://127.0.0.1:8001/docs
- http://127.0.0.1:8000/docs

## Example flow

1. `GET http://127.0.0.1:8001/admin/status` — current rates for Bank A / B / C
2. `POST http://127.0.0.1:8001/pay/A` — simulated payment (`A`, `B`, `C`)
3. `POST http://127.0.0.1:8001/admin/degrade/B` — start an outage (defaults: success 0.6, latency 1500ms, timeout 0.2)
4. `POST http://127.0.0.1:8001/admin/reset/B` — restore healthy baseline

Restarting a process clears its in-memory state.
