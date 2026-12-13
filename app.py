import csv
import io
import os
import time
import uuid
from typing import Dict, List, Optional

import stripe
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

load_dotenv()

STRIPE_SECRET_KEY = os.getenv("STRIPE_SECRET_KEY", "")
STRIPE_PUBLISHABLE_KEY = os.getenv("STRIPE_PUBLISHABLE_KEY", "")
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")
STRIPE_METER_EVENT_NAME = os.getenv("STRIPE_METER_EVENT_NAME", "sessions_audited")
STRIPE_PRICE_ID = os.getenv("STRIPE_PRICE_ID", "")
APP_BASE_URL = os.getenv("APP_BASE_URL", "http://localhost:8000").rstrip("/")

if STRIPE_SECRET_KEY:
    stripe.api_key = STRIPE_SECRET_KEY

app = FastAPI(title="ChargeGuard AI")
templates = Jinja2Templates(directory="templates")

# In-memory store for hackathon demo state (maps email -> customer record & processed webhook IDs)
CUSTOMERS_BY_EMAIL: Dict[str, dict] = {}
PROCESSED_WEBHOOK_EVENTS: set = set()
AUDIT_HISTORY: List[dict] = []


class CheckoutRequest(BaseModel):
    email: str
    company_name: str = "VoltHub Charging UK"


class AuditRequest(BaseModel):
    email: str
    customer_id: Optional[str] = None
    batch_id: Optional[str] = None
    csv_data: str


def analyze_charging_logs(csv_text: str) -> dict:
    """
    Deterministic + heuristic EV charging session audit engine.
    Flags stalled/derated sessions, zero-energy sessions, and malformed rows.
    """
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    sessions = []
    anomalies = []
    total_kwh = 0.0

    for idx, row in enumerate(reader, start=1):
        # Normalize keys to lowercase/stripped
        clean = { (k or "").strip().lower(): (v or "").strip() for k, v in row.items() }
        session_id = clean.get("session_id") or f"S-{idx:03d}"
        charger = clean.get("charger") or clean.get("plug") or "Unknown"
        try:
            duration_min = float(clean.get("duration_min") or clean.get("minutes") or 0)
        except ValueError:
            duration_min = 0.0
        try:
            kwh = float(clean.get("kwh") or clean.get("energy_kwh") or 0)
        except ValueError:
            kwh = 0.0
        notes = clean.get("notes") or clean.get("status") or ""

        total_kwh += max(kwh, 0.0)
        avg_kw = round((kwh / (duration_min / 60.0)), 2) if duration_min > 0 else 0.0

        issue = None
        if duration_min <= 0 or kwh < 0:
            issue = "Malformed telemetry (invalid duration or negative kWh)"
        elif duration_min >= 20 and avg_kw < 5.0:
            issue = f"Severe derating / stalled charge ({avg_kw} kW avg over {int(duration_min)} mins)"
        elif "fault" in notes.lower() or "error" in notes.lower() or "derat" in notes.lower():
            issue = f"Controller warning logged ({notes})"

        record = {
            "session_id": session_id,
            "charger": charger,
            "duration_min": duration_min,
            "kwh": kwh,
            "avg_kw": avg_kw,
            "status": "ANOMALY" if issue else "HEALTHY",
            "finding": issue or f"Normal delivery ({avg_kw} kW avg)",
        }
        sessions.append(record)
        if issue:
            anomalies.append(record)

    total_count = len(sessions)
    healthy_count = total_count - len(anomalies)

    if total_count == 0:
        summary = "No valid CSV rows detected. Include header: session_id,charger,duration_min,kwh,notes"
    elif len(anomalies) == 0:
        summary = (
            f"All {total_count} charging sessions operated within normal power curves "
            f"({round(total_kwh, 2)} kWh total delivered). Safe for automated settlement."
        )
    else:
        flagged_ids = ", ".join(a["session_id"] for a in anomalies)
        summary = (
            f"Audited {total_count} sessions ({round(total_kwh, 2)} kWh total): "
            f"{healthy_count} healthy, {len(anomalies)} anomalies flagged ({flagged_ids}). "
            f"Recommend connector/thermal inspection on flagged bays before customer invoicing."
        )

    return {
        "total_sessions": total_count,
        "healthy_sessions": healthy_count,
        "anomalous_sessions": len(anomalies),
        "total_kwh": round(total_kwh, 2),
        "summary": summary,
        "sessions": sessions,
    }


@app.get("/", response_class=HTMLResponse)
async def home(request: Request):
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "publishable_key": STRIPE_PUBLISHABLE_KEY,
            "meter_event_name": STRIPE_METER_EVENT_NAME,
            "price_configured": bool(STRIPE_PRICE_ID and STRIPE_SECRET_KEY),
            "checkout_status": request.query_params.get("checkout", ""),
            "customer_id": request.query_params.get("customer_id", ""),
        },
    )


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "stripe_configured": bool(STRIPE_SECRET_KEY),
        "price_configured": bool(STRIPE_PRICE_ID),
        "meter_event_name": STRIPE_METER_EVENT_NAME,
    }


@app.post("/api/create-checkout-session")
async def create_checkout_session(payload: CheckoutRequest):
    if not STRIPE_SECRET_KEY:
        raise HTTPException(status_code=400, detail="STRIPE_SECRET_KEY is missing in .env")
    if not STRIPE_PRICE_ID:
        raise HTTPException(status_code=400, detail="STRIPE_PRICE_ID is missing in .env")

    email = payload.email.strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail="Customer email is required")

    try:
        # Reuse existing customer in memory or search Stripe Sandbox
        existing = CUSTOMERS_BY_EMAIL.get(email)
        if existing and existing.get("customer_id"):
            customer_id = existing["customer_id"]
        else:
            found = stripe.Customer.list(email=email, limit=1)
            if found.data:
                customer_id = found.data[0].id
            else:
                cust = stripe.Customer.create(
                    email=email,
                    name=payload.company_name,
                    metadata={"source": "chargeguard_ai", "region": "UK_EU"},
                )
                customer_id = cust.id

        CUSTOMERS_BY_EMAIL[email] = {
            "email": email,
            "company_name": payload.company_name,
            "customer_id": customer_id,
            "status": CUSTOMERS_BY_EMAIL.get(email, {}).get("status", "pending_checkout"),
        }

        session = stripe.checkout.Session.create(
            mode="subscription",
            customer=customer_id,
            line_items=[{"price": STRIPE_PRICE_ID}],
            success_url=f"{APP_BASE_URL}/?checkout=success&customer_id={customer_id}&email={email}",
            cancel_url=f"{APP_BASE_URL}/?checkout=cancelled",
        )
        return {"checkout_url": session.url, "customer_id": customer_id}
    except stripe.error.StripeError as e:
        raise HTTPException(status_code=400, detail=str(e.user_message or e))


@app.post("/api/audit-and-meter")
async def audit_and_meter(payload: AuditRequest):
    audit_result = analyze_charging_logs(payload.csv_data)
    if audit_result["total_sessions"] == 0:
        raise HTTPException(status_code=400, detail=audit_result["summary"])

    email = payload.email.strip().lower()
    customer_id = (payload.customer_id or "").strip()

    if not customer_id and email in CUSTOMERS_BY_EMAIL:
        customer_id = CUSTOMERS_BY_EMAIL[email]["customer_id"]

    if not customer_id and STRIPE_SECRET_KEY and email:
        found = stripe.Customer.list(email=email, limit=1)
        if found.data:
            customer_id = found.data[0].id

    batch_id = (payload.batch_id or "").strip() or f"audit_{int(time.time())}_{uuid.uuid4().hex[:6]}"
    units_to_meter = audit_result["total_sessions"]

    meter_response = None
    meter_error = None

    if not STRIPE_SECRET_KEY:
        meter_error = "STRIPE_SECRET_KEY not configured; ran local audit only."
    elif not customer_id:
        meter_error = "No Stripe customer_id found. Complete Checkout first or paste a valid cus_... ID."
    else:
        try:
            event = stripe.billing.MeterEvent.create(
                event_name=STRIPE_METER_EVENT_NAME,
                payload={
                    "stripe_customer_id": customer_id,
                    "value": str(units_to_meter),
                },
                identifier=batch_id,
                timestamp=int(time.time()),
            )
            meter_response = {
                "event_name": STRIPE_METER_EVENT_NAME,
                "stripe_customer_id": customer_id,
                "value": units_to_meter,
                "identifier": batch_id,
                "status": "recorded",
                "raw_id": getattr(event, "identifier", batch_id),
            }
        except stripe.error.StripeError as e:
            meter_error = str(e.user_message or e)

    record = {
        "batch_id": batch_id,
        "email": email,
        "customer_id": customer_id,
        "audit": audit_result,
        "meter": meter_response,
        "meter_error": meter_error,
    }
    AUDIT_HISTORY.insert(0, record)
    return record


@app.get("/api/customer-status")
async def customer_status(email: str = "", customer_id: str = ""):
    email = email.strip().lower()
    cid = customer_id.strip()

    if not cid and email in CUSTOMERS_BY_EMAIL:
        cid = CUSTOMERS_BY_EMAIL[email]["customer_id"]

    if not cid and STRIPE_SECRET_KEY and email:
        found = stripe.Customer.list(email=email, limit=1)
        if found.data:
            cid = found.data[0].id

    local_info = CUSTOMERS_BY_EMAIL.get(email, {"email": email, "customer_id": cid, "status": "unknown"})

    upcoming_invoice = None
    active_subs = []

    if STRIPE_SECRET_KEY and cid:
        try:
            subs = stripe.Subscription.list(customer=cid, limit=5)
            for s in subs.data:
                active_subs.append({"id": s.id, "status": s.status})
            if active_subs:
                local_info["status"] = active_subs[0]["status"]
        except stripe.error.StripeError:
            pass

        try:
            inv = stripe.Invoice.create_preview(customer=cid)
            upcoming_invoice = {
                "currency": (inv.currency or "usd").upper(),
                "amount_due": round((inv.amount_due or 0) / 100.0, 2),
                "total": round((inv.total or 0) / 100.0, 2),
                "line_count": len(inv.lines.data) if inv.lines else 0,
            }
        except stripe.error.StripeError as e:
            upcoming_invoice = {"note": str(e.user_message or e)}

    return {
        "customer": local_info,
        "customer_id": cid,
        "subscriptions": active_subs,
        "upcoming_invoice": upcoming_invoice,
        "recent_audits": AUDIT_HISTORY[:5],
    }


@app.post("/webhook")
async def stripe_webhook(request: Request):
    raw_body = await request.body()
    sig_header = request.headers.get("stripe-signature", "")

    if not STRIPE_WEBHOOK_SECRET:
        raise HTTPException(status_code=400, detail="STRIPE_WEBHOOK_SECRET not configured")

    try:
        event = stripe.Webhook.construct_event(
            payload=raw_body,
            sig_header=sig_header,
            secret=STRIPE_WEBHOOK_SECRET,
        )
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid payload")
    except stripe.error.SignatureVerificationError:
        raise HTTPException(status_code=400, detail="Invalid webhook signature")

    event_id = event["id"]
    if event_id in PROCESSED_WEBHOOK_EVENTS:
        return JSONResponse({"status": "duplicate_ignored", "event_id": event_id})

    PROCESSED_WEBHOOK_EVENTS.add(event_id)
    event_type = event["type"]
    data_obj = event["data"]["object"]

    if event_type == "checkout.session.completed":
        cust_id = data_obj.get("customer")
        cust_email = (data_obj.get("customer_details") or {}).get("email") or data_obj.get("customer_email") or ""
        cust_email = cust_email.lower()
        if cust_email:
            CUSTOMERS_BY_EMAIL[cust_email] = {
                "email": cust_email,
                "customer_id": cust_id,
                "status": "active",
                "last_event": event_type,
            }
        else:
            for rec in CUSTOMERS_BY_EMAIL.values():
                if rec.get("customer_id") == cust_id:
                    rec["status"] = "active"
                    rec["last_event"] = event_type

    elif event_type in ("customer.subscription.updated", "customer.subscription.deleted", "invoice.paid"):
        cust_id = data_obj.get("customer")
        new_status = data_obj.get("status", "active")
        for rec in CUSTOMERS_BY_EMAIL.values():
            if rec.get("customer_id") == cust_id:
                rec["status"] = new_status
                rec["last_event"] = event_type

    return JSONResponse({"status": "processed", "event_id": event_id, "type": event_type})
