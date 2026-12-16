ALLOWED_TRANSITIONS = {
    "FAILED": [
        "ANALYZING",
        "RECOVERY_PLANNED",
        "HUMAN_REVIEW",
        "CLOSED",
    ],
    "ANALYZING": [
        "RECOVERY_PLANNED",
        "ACTION_PENDING",
        "HUMAN_REVIEW",
        "CLOSED",
    ],
    "RECOVERY_PLANNED": [
        "ANALYZING",
        "ACTION_PENDING",
        "HUMAN_REVIEW",
        "CLOSED",
    ],
    "ACTION_PENDING": [
        "RECOVERING",
        "SUCCESS",
        "FAILED",
        "HUMAN_REVIEW",
        "CLOSED",
    ],
    "RECOVERING": [
        "SUCCESS",
        "FAILED",
        "HUMAN_REVIEW",
    ],
    "SUCCESS": [
        "CLOSED",
    ],
    "HUMAN_REVIEW": [
        "ACTION_PENDING",
        "RECOVERING",
        "CLOSED",
    ],
    "CLOSED": [],
}


def can_transition(current_state: str, new_state: str) -> bool:
    allowed = ALLOWED_TRANSITIONS.get(current_state, [])
    return new_state in allowed


def transition_state(case, new_state: str) -> None:
    """Validate and apply a recovery case state transition."""
    if not can_transition(case.state, new_state):
        raise ValueError(
            f"Invalid state transition from '{case.state}' to '{new_state}'"
        )
    case.state = new_state