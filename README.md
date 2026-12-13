# ChargeGuard AI — EV Charging Station Session Audit & Metered Billing

Built for **Make it Count | Stripe x The Product Folks** (Track 1: Usage-Based).

## Quick Start (Local)
1. Copy `.env.example` to `.env` and add your Stripe Sandbox keys (`sk_test_...`, `pk_test_...`, `whsec_...`), `STRIPE_METER_EVENT_NAME`, and `STRIPE_PRICE_ID`.
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Run the server:
   ```bash
   uvicorn app:app --reload --port 8000
   ```
4. Open `http://localhost:8000` in your browser.

## Local Webhook Testing (Optional via Stripe CLI)
```bash
stripe listen --forward-to localhost:8000/webhook
```
Copy the `whsec_...` printed by Stripe CLI into `.env` (`STRIPE_WEBHOOK_SECRET`).

## Deploy to Public HTTPS URL (Render / Railway)
1. Push this folder to a private or public GitHub repo (ensure `.env` is NOT committed).
2. Create a Web Service pointing to the repo with:
   - Build command: `pip install -r requirements.txt`
   - Start command: `uvicorn app:app --host 0.0.0.0 --port $PORT`
3. Add all `.env` variables in the hosting dashboard, setting `APP_BASE_URL` to your deployed `https://...` URL.
4. Add `https://<your-deployed-url>/webhook` in Stripe Sandbox -> Developers -> Webhooks (subscribe to `checkout.session.completed`, `invoice.paid`, `customer.subscription.updated`) and update `STRIPE_WEBHOOK_SECRET` with the live endpoint signing secret.
