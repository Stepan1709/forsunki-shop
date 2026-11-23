"""Машина состояний ремонта: таблица переходов и свойства (Hypothesis)."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from app.modules.repair_clients.models import RepairJobStatus
from app.modules.repair_clients.state import (
    TERMINAL,
    TRANSITIONS,
    InvalidRepairTransitionError,
    can_transition,
    ensure_transition,
    sources_for,
)

STATUSES = list(RepairJobStatus)


def test_every_status_is_described() -> None:
    assert set(TRANSITIONS) == set(RepairJobStatus)


def test_only_in_progress_has_outgoing_transitions() -> None:
    assert TRANSITIONS[RepairJobStatus.IN_PROGRESS] == {
        RepairJobStatus.DONE,
        RepairJobStatus.CANCELLED,
    }
    assert {RepairJobStatus.DONE, RepairJobStatus.CANCELLED} == TERMINAL


@pytest.mark.parametrize("target", [RepairJobStatus.DONE, RepairJobStatus.CANCELLED])
def test_final_statuses_are_reachable_only_from_in_progress(target: RepairJobStatus) -> None:
    assert sources_for(target) == {RepairJobStatus.IN_PROGRESS}


def test_nothing_returns_to_in_progress() -> None:
    assert sources_for(RepairJobStatus.IN_PROGRESS) == frozenset()


def test_invalid_transition_is_a_conflict_not_a_silent_overwrite() -> None:
    with pytest.raises(InvalidRepairTransitionError) as error:
        ensure_transition(RepairJobStatus.DONE, RepairJobStatus.CANCELLED)
    assert error.value.status_code == 409
    ensure_transition(RepairJobStatus.IN_PROGRESS, RepairJobStatus.DONE)  # допустимый не бросает


@given(st.sampled_from(STATUSES), st.sampled_from(STATUSES))
def test_can_transition_agrees_with_sources_for(
    current: RepairJobStatus, target: RepairJobStatus
) -> None:
    # Одна таблица управляет и проверкой в коде, и условием UPDATE в БД: они не могут разойтись.
    assert can_transition(current, target) == (current in sources_for(target))


@given(st.sampled_from(sorted(TERMINAL)), st.sampled_from(STATUSES))
def test_terminal_statuses_never_change(current: RepairJobStatus, target: RepairJobStatus) -> None:
    assert not can_transition(current, target)
