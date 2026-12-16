TEMPORARY_FAILURE_REASONS = {
    "bank_technical_error",
    "network_timeout",
}

PAYMENT_METHOD_FAILURE_REASONS = {
    "card_expired",
    "expired_card",
    "invalid_cvv",
    "insufficient_funds",
}


def determine_action(amount: float, failure_reason: str, attempt_count: int) -> str:
    """Determine initial deterministic recovery action before AI analysis."""
    if attempt_count >= 2 or amount > 10000:
        return "HUMAN_REVIEW"

    if failure_reason in TEMPORARY_FAILURE_REASONS:
        return "CREATE_PAYMENT_LINK"

    if failure_reason in PAYMENT_METHOD_FAILURE_REASONS:
        return "UPDATE_PAYMENT_METHOD"

    return "HUMAN_REVIEW"