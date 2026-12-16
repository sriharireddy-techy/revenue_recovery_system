from sqlalchemy.orm import Session

from backend.action_tools import execute_recovery_action
from backend.agent import execute_tool
from backend.audit import add_audit_log
from backend.llm import analyze_payment
from backend.models import Payment, RecoveryCase
from backend.policy import validate_decision
from backend.state_machine import transition_state


class CaseNotFoundError(ValueError):
    pass


class InvalidStateError(ValueError):
    pass


def _target_state_for_action(final_action: str) -> str:
    if final_action == "HUMAN_REVIEW":
        return "HUMAN_REVIEW"
    if final_action == "STOP":
        return "CLOSED"
    return "ACTION_PENDING"


def run_recovery_analysis(db: Session, case_id: str) -> dict:
    """Analyze a recovery case with AI + deterministic policy and enforce state transitions."""
    case = (
        db.query(RecoveryCase)
        .filter(RecoveryCase.case_id == case_id)
        .first()
    )
    if not case:
        raise CaseNotFoundError("Recovery case not found")

    try:
        transition_state(case, "ANALYZING")
    except ValueError as exc:
        raise InvalidStateError(str(exc)) from exc

    payment = execute_tool(
        "get_payment_details",
        {"payment_id": case.payment_id},
        db=db,
    )
    if "error" in payment:
        raise CaseNotFoundError(payment["error"])

    customer_history = execute_tool(
        "get_customer_history",
        {"customer_id": case.customer_id},
        db=db,
    )

    decision = analyze_payment(payment, customer_history)

    final_action = validate_decision(
        action=decision.action,
        confidence=decision.confidence,
        amount=payment["amount"],
        attempt_count=payment["attempt_count"],
        payment_status=payment["status"],
        previous_opt_out=customer_history.get("previous_opt_out", False),
    )

    action_result = None
    if final_action in {"CREATE_PAYMENT_LINK", "UPDATE_PAYMENT_METHOD"}:
        action_result = execute_recovery_action(
            action=final_action,
            payment_id=payment["payment_id"],
            customer_id=payment["customer_id"],
            amount=payment["amount"],
        )

    case.recommended_action = decision.action
    case.confidence = decision.confidence
    case.last_result = final_action

    target_state = _target_state_for_action(final_action)
    try:
        transition_state(case, target_state)
    except ValueError as exc:
        raise InvalidStateError(str(exc)) from exc

    db.commit()
    db.refresh(case)

    add_audit_log(
        db=db,
        case_id=case.case_id,
        event_type="AI_DECISION",
        description=decision.reason,
        decision=decision.action,
        result=final_action,
    )

    return {
        "case_id": case.case_id,
        "payment_id": case.payment_id,
        "ai_action": decision.action,
        "confidence": decision.confidence,
        "reason": decision.reason,
        "final_action": final_action,
        "state": case.state,
        "action_result": action_result,
    }


def resolve_human_review(
    db: Session,
    case_id: str,
    decision: str,
    notes: str | None = None,
) -> dict:
    """Resolve a case awaiting human review and execute or close it."""
    case = (
        db.query(RecoveryCase)
        .filter(RecoveryCase.case_id == case_id)
        .first()
    )
    if not case:
        raise CaseNotFoundError("Recovery case not found")

    if case.state != "HUMAN_REVIEW":
        raise InvalidStateError(
            f"Case '{case_id}' is in state '{case.state}', expected 'HUMAN_REVIEW'"
        )

    payment = (
        db.query(Payment)
        .filter(Payment.payment_id == case.payment_id)
        .first()
    )
    if not payment:
        raise CaseNotFoundError("Payment not found")

    action_result = None
    if decision in {"CREATE_PAYMENT_LINK", "UPDATE_PAYMENT_METHOD"}:
        action_result = execute_recovery_action(
            action=decision,
            payment_id=payment.payment_id,
            customer_id=payment.customer_id,
            amount=payment.amount,
        )
        transition_state(case, "ACTION_PENDING")
    else:
        action_result = execute_recovery_action(
            action="STOP",
            payment_id=payment.payment_id,
            customer_id=payment.customer_id,
            amount=payment.amount,
        )
        transition_state(case, "CLOSED")

    case.recommended_action = decision
    case.last_result = decision
    db.commit()
    db.refresh(case)

    add_audit_log(
        db=db,
        case_id=case.case_id,
        event_type="HUMAN_REVIEW_RESOLVED",
        description=notes or f"Human reviewer selected {decision}",
        decision=decision,
        result=case.state,
    )

    return {
        "case_id": case.case_id,
        "payment_id": case.payment_id,
        "decision": decision,
        "state": case.state,
        "action_result": action_result,
    }


def handle_payment_webhook(
    db: Session,
    payment_id: str,
    status: str,
    failure_reason: str | None = None,
) -> dict:
    """Process a payment status webhook and close or update the active recovery case."""
    payment = (
        db.query(Payment)
        .filter(Payment.payment_id == payment_id)
        .first()
    )
    if not payment:
        raise CaseNotFoundError("Payment not found")

    payment.status = status
    if status == "failed":
        payment.attempt_count += 1
        if failure_reason:
            payment.failure_reason = failure_reason

    case = (
        db.query(RecoveryCase)
        .filter(
            RecoveryCase.payment_id == payment_id,
            RecoveryCase.state != "CLOSED",
        )
        .order_by(RecoveryCase.created_at.desc())
        .first()
    )
    if not case:
        db.commit()
        return {
            "payment_id": payment_id,
            "status": status,
            "case_id": None,
            "state": None,
        }

    if status == "captured":
        if case.state == "ACTION_PENDING":
            transition_state(case, "RECOVERING")
        if case.state == "RECOVERING":
            transition_state(case, "SUCCESS")
        if case.state == "SUCCESS":
            transition_state(case, "CLOSED")
        case.last_result = "RECOVERED"
    else:
        case.attempt_count = payment.attempt_count
        if case.state == "ACTION_PENDING":
            transition_state(case, "FAILED")
        if case.attempt_count >= 2 and case.state == "FAILED":
            transition_state(case, "HUMAN_REVIEW")
            case.last_result = "HUMAN_REVIEW"
        else:
            case.last_result = "RETRY_FAILED"

    db.commit()
    db.refresh(case)

    add_audit_log(
        db=db,
        case_id=case.case_id,
        event_type="WEBHOOK_RECEIVED",
        description=f"Webhook reported payment status '{status}'",
        decision=status,
        result=case.state,
    )

    return {
        "payment_id": payment_id,
        "status": status,
        "case_id": case.case_id,
        "state": case.state,
        "last_result": case.last_result,
    }
