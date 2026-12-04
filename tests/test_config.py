import pytest
from pydantic import ValidationError

from trip_app.core.config import Settings


@pytest.fixture(autouse=True)
def clean_settings_environment(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)


def test_local_defaults():
    settings = Settings()
    assert settings.app_env == "development"
    assert settings.log_level == "INFO"
    assert settings.llm_pool_size == 2
    assert settings.llm_max_waiters == 8
    assert settings.llm_acquire_timeout_seconds == 5
    assert settings.llm_call_timeout_seconds == 30
    assert settings.shutdown_grace_seconds == 5


def test_environment_overrides_dotenv(monkeypatch, tmp_path):
    (tmp_path / ".env").write_text("APP_ENV=test\nLLM_POOL_SIZE=3\nLOG_LEVEL=warning\n")
    monkeypatch.setenv("LLM_POOL_SIZE", "4")
    settings = Settings()
    assert settings.app_env == "test"
    assert settings.llm_pool_size == 4
    assert settings.log_level == "WARNING"


def test_dotenv_can_be_disabled(tmp_path):
    (tmp_path / ".env").write_text("LLM_POOL_SIZE=9\n")
    assert Settings(_env_file=None).llm_pool_size == 2


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("app_env", "staging"),
        ("log_level", "TRACE"),
        ("llm_pool_size", 0),
        ("llm_pool_size", -1),
        ("llm_pool_size", 1.5),
        ("llm_pool_size", True),
        ("llm_max_waiters", -1),
        ("llm_max_waiters", True),
    ],
)
def test_invalid_settings_are_rejected(field, value):
    with pytest.raises(ValidationError):
        Settings(**{field: value})


@pytest.mark.parametrize(
    "field", ["llm_acquire_timeout_seconds", "llm_call_timeout_seconds", "shutdown_grace_seconds"]
)
@pytest.mark.parametrize("value", [0, -1, float("inf"), float("-inf"), float("nan"), True])
def test_timeouts_must_be_finite_and_positive(field, value):
    with pytest.raises(ValidationError):
        Settings(**{field: value})


def test_waiting_can_be_disabled():
    assert Settings(llm_max_waiters=0).llm_max_waiters == 0


def test_settings_are_immutable():
    settings = Settings()
    with pytest.raises(ValidationError):
        settings.llm_pool_size = 4


def test_validation_message_hides_environment_input(monkeypatch):
    secret = "private-provider-secret-value"
    monkeypatch.setenv("APP_ENV", secret)
    with pytest.raises(ValidationError) as error:
        Settings()
    assert secret not in str(error.value)


def test_unknown_dotenv_values_do_not_become_settings(tmp_path):
    secret = "private-provider-secret-value"
    (tmp_path / ".env").write_text(f"UNKNOWN_PROVIDER_TOKEN={secret}\n")
    settings = Settings()
    assert secret not in repr(settings)
    assert not hasattr(settings, "unknown_provider_token")


def test_recommendation_model_requires_nonblank_key_without_leaking_it():
    with pytest.raises(ValidationError, match="OPENAI_API_KEY"):
        Settings(recommendation_model="model", openai_api_key=" ")
    settings = Settings(recommendation_model=" model ", openai_api_key="private-model-key")
    assert settings.recommendation_model == "model"
    assert "private-model-key" not in repr(settings)
