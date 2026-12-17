# RecoverAI — Revenue Recovery System

AI-assisted failed-payment recovery backend built with **FastAPI**, **SQLAlchemy**, and **Gemini**, guarded by a deterministic policy engine, state machine, and audit log.

## Architecture

1. **Ingest (`POST /payment/failed`)**: Records or updates the failed payment and idempotently creates/updates an open `RecoveryCase` in `RECOVERY_PLANNED`.
2. **AI + Policy Analysis (`POST /recovery/{case_id}/analyze`)**:
   - Transitions the case through `ANALYZING`.
   - Fetches payment details and customer history (including prior `STOP` opt-outs).
   - Requests a structured `AIDecision` from Gemini.
   - Enforces deterministic safety rules in `backend/policy.py` (`amount > 10000`, `attempt_count >= 2`, `confidence < 0.75`, `captured` or `previous_opt_out`).
   - Executes simulated recovery actions (`CREATE_PAYMENT_LINK` / `UPDATE_PAYMENT_METHOD`) and writes an `AI_DECISION` audit log.
3. **Human Review (`POST /recovery/{case_id}/review`)**: Allows operators to approve a recovery action or close escalated `HUMAN_REVIEW` cases.
4. **Payment Webhooks (`POST /webhooks/payment` & `POST /webhooks/razorpay`)**: Transitions `ACTION_PENDING` cases to `CLOSED` (`RECOVERED`) on `captured`/`payment_link.paid`, or escalates repeated failures. `/webhooks/razorpay` verifies `X-Razorpay-Signature` using `RAZORPAY_WEBHOOK_SECRET`.

## Local Setup

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Set `GEMINI_API_KEY` in `.env`, then run the API:

```bash
uvicorn backend.main:app --reload
```

## Running Tests

```bash
pytest -v
```
