import pytest
from backend.state_machine import can_transition, transition_state


class DummyCase:
    def __init__(self, state: str):
        self.state = state


def test_failed_to_analyzing():
    assert can_transition("FAILED", "ANALYZING")


def test_success_cannot_recover():
    assert not can_transition("SUCCESS", "RECOVERING")


def test_closed_cannot_change():
    assert not can_transition("CLOSED", "RECOVERING")


def test_transition_state_updates_valid_state():
    case = DummyCase("RECOVERY_PLANNED")
    transition_state(case, "ANALYZING")
    assert case.state == "ANALYZING"


def test_transition_state_rejects_invalid_transition():
    case = DummyCase("CLOSED")
    with pytest.raises(ValueError):
        transition_state(case, "ANALYZING")
