ALLOWED_ACTIONS = {
    "CREATE_PAYMENT_LINK",
    "UPDATE_PAYMENT_METHOD",
    "HUMAN_REVIEW",
    "STOP",
}


def validate_decision(
    action: str,
    confidence: float,
    amount: float,
    attempt_count: int,
    payment_status: str,
    previous_opt_out: bool = False,
) -> str:
    """Enforce deterministic safety guardrails over the AI's recommended action."""
    if payment_status == "captured" or previous_opt_out:
        return "STOP"

    if action not in ALLOWED_ACTIONS:
        return "HUMAN_REVIEW"

    if confidence < 0.75:
        return "HUMAN_REVIEW"

    if amount > 10000:
        return "HUMAN_REVIEW"

    if attempt_count >= 2:
        return "HUMAN_REVIEW"

    return action