from app.common.config import Settings


def test_auth_settings_have_documented_defaults_and_separate_secrets():
    settings = Settings(
        jwt_secret_key="jwt-secret",
        invite_code_hash_secret="invite-secret",
        _env_file=None,
    )

    assert settings.jwt_secret_key == "jwt-secret"
    assert settings.invite_code_hash_secret == "invite-secret"
    assert settings.jwt_secret_key != settings.invite_code_hash_secret
    assert settings.jwt_algorithm == "HS256"
    assert settings.access_token_ttl_minutes == 15
    assert settings.refresh_token_ttl_days == 60
    assert settings.join_store_token_ttl_minutes == 10
    assert settings.enable_dev_auth_token is False


def test_dev_auth_token_setting_can_be_enabled_from_env(monkeypatch):
    monkeypatch.setenv("TEMPIO_ENABLE_DEV_AUTH_TOKEN", "true")

    settings = Settings(
        jwt_secret_key="jwt-secret",
        invite_code_hash_secret="invite-secret",
        _env_file=None,
    )

    assert settings.enable_dev_auth_token is True
