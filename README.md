# ChargeGuard AI

**Automated EV Charging Session Audit & Usage-Based Billing**  
*Built for Make it Count (Stripe x The Product Folks) — Track 1: Usage-Based*

ChargeGuard AI helps commercial EV charging-station operators (UK/EU B2B) automatically audit daily charging session logs, flag stalled or derated bays, and record audited sessions to a **Stripe Billing Meter** (`Sum` aggregation) on a recurring usage-based subscription.

---

## Key Features

- **Operator Onboarding (Stripe Checkout):** Onboard overseas EV station operators in `USD` using Stripe Hosted Checkout.
- **Verified Webhooks (`/webhook`):** Signature-verified (`whsec_...`) with event-ID deduplication (`evt_...`) to activate subscriptions reliably.
- **CSV Log Upload & AI Session Audit:** Upload a `.csv` file (or paste logs) to detect thermal/power derating, stalled handshakes, and controller faults.
- **Idempotent Usage Metering:** Reports audited session counts to a Stripe Billing Meter (`chargeguard_sessions_audited`) with a unique `identifier` per batch so retries never double-count.
- **Upcoming Invoice Preview:** Displays live accrued usage charges from Stripe.

---

## Project Structure

```text
chargeguard-ai/
├── app.py                  # FastAPI backend (Checkout, Audit, MeterEvent, Webhook)
├── templates/
│   └── index.html          # Single-page UI with CSV upload & Stripe status
├── sample_logs/            # Synthetic UK/EU EV charging session CSVs for testing
├── requirements.txt        # Python dependencies
├── Procfile                # Render / Railway start command
└── .env.example            # Environment variable template
```

---

## Local Setup

1. **Create a virtual environment & install dependencies:**
   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .venv\Scripts\Activate.ps1
   # macOS/Linux:
   # source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. **Configure environment variables:**
   Copy `.env.example` to `.env` and fill in your Stripe Sandbox keys:
   - `STRIPE_SECRET_KEY` (`sk_test_...`)
   - `STRIPE_PUBLISHABLE_KEY` (`pk_test_...`)
   - `STRIPE_PRICE_ID` (`price_...` linked to your `Sum` meter)
   - `STRIPE_METER_EVENT_NAME` (`chargeguard_sessions_audited`)
   - `STRIPE_WEBHOOK_SECRET` (`whsec_...`)
   - `APP_BASE_URL` (`http://localhost:8000`)

3. **Forward Stripe Webhooks locally:**
   ```bash
   stripe login
   stripe listen --events checkout.session.completed,customer.subscription.created,customer.subscription.updated --forward-to localhost:8000/webhook
   ```

4. **Start the server:**
   ```bash
   uvicorn app:app --reload --port 8000
   ```
   Open `http://localhost:8000` in your browser.

---

## Deployment (Render / Railway)

- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `uvicorn app:app --host 0.0.0.0 --port $PORT`
- Add a webhook endpoint in **Stripe Dashboard → Developers → Webhooks** pointing to `https://<your-app-url>/webhook` and set `STRIPE_WEBHOOK_SECRET` + `APP_BASE_URL` in your host's environment variables.
