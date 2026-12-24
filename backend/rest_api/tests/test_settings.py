from src.core.config import SettingsFactory


def test_settings_ignore_obsolete_variables():
    assert SettingsFactory.model_config["extra"] == "ignore"
    assert "SUPERUSER_EMAIL" not in SettingsFactory.model_fields
    assert "SUPERUSER_PASSWORD" not in SettingsFactory.model_fields
