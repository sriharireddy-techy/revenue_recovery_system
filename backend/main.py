import json
import os

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from sqlalchemy.orm import Session

from backend import models
from backend.action_tools import verify_razorpay_webhook_signature
from backend.audit import add_audit_log
from backend.case_service import generate_case_id
from backend.database import Base, SessionLocal, engine
from backend.recovery import determine_action
from backend.recovery_service import (
    CaseNotFoundError,
    InvalidStateError,
    handle_payment_webhook,
    resolve_human_review,
    run_recovery_analysis,
)
from backend.schemas import (
    HumanReviewDecision,
    PaymentFailure,
    PaymentWebhookEvent,
)
from backend.state_machine import transition_state

Base.metadata.create_all(bind=engine)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


app = FastAPI(title="RecoverAI")


@app.get("/")
def home():
    return {"message": "RecoverAI is running"}


@app.post("/payment/failed")
def payment_failed(payment: PaymentFailure, db: Session = Depends(get_db)):
    existing_payment = (
        db.query(models.Payment)
        .filter(models.Payment.payment_id == payment.payment_id)
        .first()
    )

    if existing_payment:
        existing_payment.customer_id = payment.customer_id
        existing_payment.amount = payment.amount
        existing_payment.status = "failed"
        existing_payment.failure_reason = payment.failure_reason
        existing_payment.attempt_count = payment.attempt_count
    else:
        existing_payment = models.Payment(
            payment_id=payment.payment_id,
            customer_id=payment.customer_id,
            amount=payment.amount,
            status="failed",
            failure_reason=payment.failure_reason,
            attempt_count=payment.attempt_count,
        )
        db.add(existing_payment)

    db.commit()

    action = determine_action(
        payment.amount,
        payment.failure_reason,
        payment.attempt_count,
    )

    # Reuse an open recovery case for this payment_id to keep ingestion idempotent.
    case = (
        db.query(models.RecoveryCase)
        .filter(
            models.RecoveryCase.payment_id == payment.payment_id,
            models.RecoveryCase.state != "CLOSED",
        )
        .first()
    )

    if case:
        case.recommended_action = action
        case.attempt_count = payment.attempt_count
        if case.state == "FAILED":
            transition_state(case, "RECOVERY_PLANNED")
    else:
        case = models.RecoveryCase(
            case_id=generate_case_id(),
            payment_id=payment.payment_id,
            customer_id=payment.customer_id,
            state="FAILED",
            recommended_action=action,
            attempt_count=payment.attempt_count,
        )
        transition_state(case, "RECOVERY_PLANNED")
        db.add(case)

    db.commit()
    db.refresh(case)

    add_audit_log(
        db=db,
        case_id=case.case_id,
        event_type="PAYMENT_FAILED",
        description=f"Payment failure received ({payment.failure_reason})",
        decision=action,
    )

    return {
        "payment_id": payment.payment_id,
        "case_id": case.case_id,
        "state": case.state,
        "recommended_action": action,
    }


@app.get("/payments")
@app.get("/payment")
def list_payments(db: Session = Depends(get_db)):
    return db.query(models.Payment).all()


@app.get("/payments/{payment_id}")
def get_payment(payment_id: str, db: Session = Depends(get_db)):
    payment = (
        db.query(models.Payment)
        .filter(models.Payment.payment_id == payment_id)
        .first()
    )
    if not payment:
        raise HTTPException(status_code=404, detail="Payment not found")
    return payment


@app.get("/recovery/cases")
def get_recovery_cases(db: Session = Depends(get_db)):
    return db.query(models.RecoveryCase).all()


@app.get("/recovery/cases/{case_id}")
def get_recovery_case(case_id: str, db: Session = Depends(get_db)):
    case = (
        db.query(models.RecoveryCase)
        .filter(models.RecoveryCase.case_id == case_id)
        .first()
    )
    if not case:
        raise HTTPException(status_code=404, detail="Recovery case not found")
    return case


@app.get("/audit/{case_id}")
def get_audit_logs(case_id: str, db: Session = Depends(get_db)):
    return (
        db.query(models.AuditLog)
        .filter(models.AuditLog.case_id == case_id)
        .order_by(models.AuditLog.created_at)
        .all()
    )


@app.post("/recovery/{case_id}/analyze")
def analyze_recovery_case(case_id: str, db: Session = Depends(get_db)):
    try:
        return run_recovery_analysis(db=db, case_id=case_id)
    except CaseNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except InvalidStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.post("/recovery/{case_id}/review")
def review_recovery_case(
    case_id: str,
    payload: HumanReviewDecision,
    db: Session = Depends(get_db),
):
    try:
        return resolve_human_review(
            db=db,
            case_id=case_id,
            decision=payload.decision,
            notes=payload.notes,
        )
    except CaseNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except InvalidStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.post("/webhooks/payment")
def payment_webhook(
    event: PaymentWebhookEvent,
    db: Session = Depends(get_db),
):
    try:
        return handle_payment_webhook(
            db=db,
            payment_id=event.payment_id,
            status=event.status,
            failure_reason=event.failure_reason,
        )
    except CaseNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except InvalidStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.post("/webhooks/razorpay")
async def razorpay_webhook(
    request: Request,
    x_razorpay_signature: str | None = Header(default=None),
    db: Session = Depends(get_db),
):
    webhook_secret = os.getenv("RAZORPAY_WEBHOOK_SECRET", "").strip()
    if not webhook_secret:
        raise HTTPException(
            status_code=500,
            detail="RAZORPAY_WEBHOOK_SECRET is not configured",
        )

    if not x_razorpay_signature:
        raise HTTPException(
            status_code=400,
            detail="Missing X-Razorpay-Signature header",
        )

    raw_body = (await request.body()).decode("utf-8")
    if not verify_razorpay_webhook_signature(
        raw_body=raw_body,
        signature=x_razorpay_signature,
        webhook_secret=webhook_secret,
    ):
        raise HTTPException(
            status_code=400,
            detail="Invalid Razorpay webhook signature",
        )

    try:
        payload = json.loads(raw_body)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc

    event_name = payload.get("event")
    event_payload = payload.get("payload", {})
    payment_link_entity = event_payload.get("payment_link", {}).get("entity", {})
    payment_entity = event_payload.get("payment", {}).get("entity", {})

    payment_link_id = payment_link_entity.get("id")
    payment_id = (
        payment_link_entity.get("reference_id")
        or payment_entity.get("notes", {}).get("payment_id")
    )

    if event_name in {"payment_link.paid", "payment.captured"}:
        status = "captured"
        failure_reason = None
    elif event_name in {
        "payment.failed",
        "payment_link.expired",
        "payment_link.cancelled",
    }:
        status = "failed"
        failure_reason = payment_entity.get("error_description") or event_name
    else:
        return {"status": "ignored", "event": event_name}

    try:
        return handle_payment_webhook(
            db=db,
            payment_id=payment_id,
            status=status,
            failure_reason=failure_reason,
            payment_link_id=payment_link_id,
        )
    except CaseNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except InvalidStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

