import pytest
from pydantic import ValidationError

from trip_app.core.config import Settings


@pytest.mark.parametrize(
    "field",
    [
        "guest_session_ttl_seconds",
        "invite_ttl_seconds",
        "gps_max_age_seconds",
        "gps_max_accuracy_meters",
        "gps_max_future_seconds",
    ],
)
@pytest.mark.parametrize("value", [0, -1, True, float("inf"), float("nan")])
def test_participation_limits_are_positive_finite(field, value):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{field: value})


def test_approved_development_defaults():
    s = Settings(_env_file=None)
    assert (s.guest_session_ttl_seconds, s.invite_ttl_seconds) == (2592000, 86400)
    assert (s.gps_max_age_seconds, s.gps_max_accuracy_meters, s.gps_max_future_seconds) == (
        60,
        50,
        10,
    )
