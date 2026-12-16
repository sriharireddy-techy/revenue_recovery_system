from backend.policy import validate_decision
from backend.recovery import determine_action


def test_determine_action_temporary_failures():
    assert determine_action(500, "bank_technical_error", 1) == "CREATE_PAYMENT_LINK"
    assert determine_action(500, "network_timeout", 1) == "CREATE_PAYMENT_LINK"


def test_determine_action_payment_method_failures():
    assert determine_action(500, "card_expired", 1) == "UPDATE_PAYMENT_METHOD"
    assert determine_action(500, "expired_card", 1) == "UPDATE_PAYMENT_METHOD"
    assert determine_action(500, "insufficient_funds", 1) == "UPDATE_PAYMENT_METHOD"


def test_determine_action_guardrails():
    assert determine_action(15000, "network_timeout", 1) == "HUMAN_REVIEW"
    assert determine_action(500, "network_timeout", 2) == "HUMAN_REVIEW"
    assert determine_action(500, "some_unknown_code", 1) == "HUMAN_REVIEW"


def test_validate_decision_allows_safe_ai_action():
    assert (
        validate_decision(
            action="CREATE_PAYMENT_LINK",
            confidence=0.9,
            amount=1000,
            attempt_count=1,
            payment_status="failed",
        )
        == "CREATE_PAYMENT_LINK"
    )


def test_validate_decision_enforces_guardrails():
    assert (
        validate_decision("CREATE_PAYMENT_LINK", 0.9, 1000, 1, "captured")
        == "STOP"
    )
    assert (
        validate_decision(
            "CREATE_PAYMENT_LINK",
            0.9,
            1000,
            1,
            "failed",
            previous_opt_out=True,
        )
        == "STOP"
    )
    assert (
        validate_decision("CREATE_PAYMENT_LINK", 0.6, 1000, 1, "failed")
        == "HUMAN_REVIEW"
    )
    assert (
        validate_decision("CREATE_PAYMENT_LINK", 0.95, 15000, 1, "failed")
        == "HUMAN_REVIEW"
    )
    assert (
        validate_decision("CREATE_PAYMENT_LINK", 0.95, 1000, 2, "failed")
        == "HUMAN_REVIEW"
    )
    assert (
        validate_decision("INVALID_ACTION", 0.95, 1000, 1, "failed")
        == "HUMAN_REVIEW"
    )
