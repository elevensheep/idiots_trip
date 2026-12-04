"""DB와 분리한 모임 입력·위치 경계 검증."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from trip_app.core.config import Settings
from trip_app.core.domain_errors import DomainError
from trip_app.meetings.schemas import Context, Location
from trip_app.meetings.service import validate_location

NOW = datetime(2026, 12, 4, tzinfo=UTC)


def location(**overrides):
    return Location(
        **{
            "latitude": 37.5,
            "longitude": 127,
            "accuracy_meters": 50,
            "measured_at": NOW,
            **overrides,
        }
    )


@pytest.mark.parametrize("seconds", [0, 60, -10])
def test_gps_exact_time_and_accuracy_boundaries(seconds):
    validate_location(
        location(measured_at=NOW - timedelta(seconds=seconds)), Settings(_env_file=None), NOW
    )


@pytest.mark.parametrize(
    ("overrides", "code"),
    [
        ({"measured_at": NOW - timedelta(seconds=60.001)}, "gps_stale"),
        ({"measured_at": NOW + timedelta(seconds=10.001)}, "gps_future"),
        ({"accuracy_meters": 50.001}, "gps_inaccurate"),
    ],
)
def test_gps_failure_codes(overrides, code):
    with pytest.raises(DomainError) as error:
        validate_location(location(**overrides), Settings(_env_file=None), NOW)
    assert error.value.code == code


@pytest.mark.parametrize(
    "overrides",
    [
        {"latitude": 91},
        {"latitude": -91},
        {"longitude": 181},
        {"longitude": -181},
        {"accuracy_meters": -1},
        {"latitude": float("nan")},
        {"longitude": float("inf")},
        {"accuracy_meters": float("inf")},
        {"measured_at": datetime(2026, 12, 4)},
        {"user_id": "not accepted"},
    ],
)
def test_invalid_location_format(overrides):
    with pytest.raises(ValidationError):
        location(**overrides)


def test_custom_purpose_has_explicit_description():
    assert Context(purpose="custom", custom_purpose="함께 산책").custom_purpose == "함께 산책"
    for values in (
        {"purpose": "custom"},
        {"purpose": "custom", "custom_purpose": " "},
        {"purpose": "cafe", "custom_purpose": "extra"},
        {"constraints": "x" * 501},
        {"user_id": "spoof"},
    ):
        with pytest.raises(ValidationError):
            Context(**values)


def test_context_patch_preserves_omitted_and_clears_explicit_null():
    from trip_app.meetings.schemas import UpdateContext
    from trip_app.meetings.service import merge_context

    current = Context(purpose="cafe", constraints="조용한 곳")
    assert merge_context(current, UpdateContext(expected_version=1)) == current
    changed = merge_context(current, UpdateContext(expected_version=1, constraints=None))
    assert changed.purpose == "cafe"
    assert changed.constraints is None
    changed = merge_context(current, UpdateContext(expected_version=1, constraints="테라스"))
    assert changed.purpose == "cafe"
    assert changed.constraints == "테라스"
    with pytest.raises(ValidationError):
        UpdateContext(expected_version=1, purpose=None)


def test_custom_context_patch_validates_merged_state():
    from trip_app.meetings.schemas import UpdateContext
    from trip_app.meetings.service import merge_context

    current = Context(purpose="custom", custom_purpose="동네 산책", constraints="나무 그늘")
    changed = merge_context(current, UpdateContext(expected_version=1, constraints=None))
    assert changed.purpose == "custom"
    assert changed.custom_purpose == "동네 산책"
    assert changed.constraints is None
    with pytest.raises(DomainError) as error:
        merge_context(current, UpdateContext(expected_version=1, custom_purpose=None))
    assert error.value.status_code == 422
    changed = merge_context(
        current, UpdateContext(expected_version=1, purpose="any", custom_purpose=None)
    )
    assert changed.purpose == "any" and changed.custom_purpose is None
