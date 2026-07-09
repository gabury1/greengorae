from app.common.config import Settings
from app.common.error import AuthErrorCode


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
    assert settings.environment == ""
    assert settings.allows_dev_dashboard_auth is False
    assert settings.google_oauth_client_id == ""
    assert not hasattr(settings, "google_oauth_client" + "_secret")
    assert settings.apple_client_id == ""
    assert settings.apple_ios_client_id == ""
    assert not hasattr(settings, "apple_android_client" + "_id")
    assert settings.apple_team_id == ""
    assert settings.apple_key_id == ""
    assert settings.apple_private_key == ""
    assert settings.apple_private_key_path == ""
    assert not hasattr(settings, "apple_android_package" + "_id")
    assert settings.kakao_app_id == ""
    assert settings.supabase_project_url == ""
    assert settings.supabase_anon_key == ""
    assert settings.supabase_jwt_issuer == ""
    assert settings.supabase_jwt_audience == "authenticated"
    assert settings.is_dashboard_supabase_auth_configured is False


def test_auth_error_codes_do_not_expose_legacy_provider_token_alias():
    assert AuthErrorCode.PROVIDER_CREDENTIAL_INVALID.name == "PROVIDER_CREDENTIAL_INVALID"
    assert not hasattr(AuthErrorCode, "AUTH_PROVIDER" + "_TOKEN_INVALID")


def test_dev_auth_token_setting_can_be_enabled_from_env(monkeypatch):
    monkeypatch.setenv("TEMPIO_ENABLE_DEV_AUTH_TOKEN", "true")

    settings = Settings(
        jwt_secret_key="jwt-secret",
        invite_code_hash_secret="invite-secret",
        _env_file=None,
    )

    assert settings.enable_dev_auth_token is True


def test_dev_dashboard_auth_requires_explicit_local_environment(monkeypatch):
    monkeypatch.setenv("TEMPIO_ENABLE_DEV_DASHBOARD_AUTH", "true")
    settings = Settings(
        jwt_secret_key="jwt-secret",
        invite_code_hash_secret="invite-secret",
        _env_file=None,
    )

    assert settings.enable_dev_dashboard_auth is True
    assert settings.allows_dev_dashboard_auth is False

    monkeypatch.setenv("TEMPIO_ENVIRONMENT", "local")
    local_settings = Settings(
        jwt_secret_key="jwt-secret",
        invite_code_hash_secret="invite-secret",
        _env_file=None,
    )

    assert local_settings.allows_dev_dashboard_auth is True
    assert local_settings.is_production is False


def test_production_environment_is_not_dev_dashboard_auth_allowed(monkeypatch):
    monkeypatch.setenv("TEMPIO_ENVIRONMENT", "production")
    settings = Settings(
        jwt_secret_key="jwt-secret",
        invite_code_hash_secret="invite-secret",
        _env_file=None,
    )

    assert settings.is_production is True
    assert settings.allows_dev_dashboard_auth is False


def test_dashboard_supabase_auth_config_detection(monkeypatch):
    monkeypatch.setenv("TEMPIO_SUPABASE_PROJECT_URL", "https://example.supabase.co")
    monkeypatch.setenv("TEMPIO_SUPABASE_ANON_KEY", "anon-key")
    settings = Settings(
        jwt_secret_key="jwt-secret",
        invite_code_hash_secret="invite-secret",
        _env_file=None,
    )

    assert settings.is_dashboard_supabase_auth_configured is True
