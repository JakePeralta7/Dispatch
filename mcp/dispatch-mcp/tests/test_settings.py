import dataclasses

import pytest

from dispatch_mcp.server import Settings, env_bool, load_settings


def base_env(**overrides):
    env = {
        "DISPATCH_URL": "https://dispatch.invalid",
        "DISPATCH_API_TOKEN": "secret",
    }
    env.update(overrides)
    return {k: v for k, v in env.items() if v is not None}


class TestLoadSettings:
    def test_defaults(self):
        s = load_settings(base_env())
        assert s == Settings(
            url="https://dispatch.invalid",
            api_token="secret",
            timeout=30.0,
            read_only=False,
            max_rows=100,
        )

    def test_full_custom(self):
        s = load_settings(
            base_env(
                DISPATCH_TIMEOUT="60",
                DISPATCH_READ_ONLY="true",
                DISPATCH_MAX_ROWS="250",
            )
        )
        assert s.timeout == 60.0
        assert s.read_only is True
        assert s.max_rows == 250

    def test_fractional_timeout(self):
        assert load_settings(base_env(DISPATCH_TIMEOUT="2.5")).timeout == 2.5

    def test_url_trailing_slash_stripped(self):
        s = load_settings(base_env(DISPATCH_URL="https://dispatch.invalid/"))
        assert s.url == "https://dispatch.invalid"

    def test_missing_url_raises(self):
        with pytest.raises(RuntimeError, match="DISPATCH_URL"):
            load_settings({"DISPATCH_API_TOKEN": "secret"})

    def test_missing_token_raises(self):
        with pytest.raises(RuntimeError, match="DISPATCH_API_TOKEN"):
            load_settings({"DISPATCH_URL": "https://dispatch.invalid"})

    def test_blank_url_raises(self):
        with pytest.raises(RuntimeError, match="DISPATCH_URL"):
            load_settings(base_env(DISPATCH_URL="  "))

    def test_blank_token_raises(self):
        with pytest.raises(RuntimeError, match="DISPATCH_API_TOKEN"):
            load_settings(base_env(DISPATCH_API_TOKEN=""))

    @pytest.mark.parametrize("value", ["true", "TRUE", "1", "Yes", "on"])
    def test_bool_true_variants(self, value):
        assert load_settings(base_env(DISPATCH_READ_ONLY=value)).read_only is True

    @pytest.mark.parametrize("value", ["false", "FALSE", "0", "No", "off"])
    def test_bool_false_variants(self, value):
        assert load_settings(base_env(DISPATCH_READ_ONLY=value)).read_only is False

    def test_invalid_bool_raises(self):
        with pytest.raises(RuntimeError, match="DISPATCH_READ_ONLY"):
            load_settings(base_env(DISPATCH_READ_ONLY="maybe"))

    def test_invalid_timeout_raises(self):
        with pytest.raises(RuntimeError, match="DISPATCH_TIMEOUT"):
            load_settings(base_env(DISPATCH_TIMEOUT="abc"))

    def test_nonpositive_timeout_raises(self):
        with pytest.raises(RuntimeError, match="DISPATCH_TIMEOUT"):
            load_settings(base_env(DISPATCH_TIMEOUT="0"))

    @pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
    def test_nonfinite_timeout_raises(self, value):
        with pytest.raises(RuntimeError, match="DISPATCH_TIMEOUT"):
            load_settings(base_env(DISPATCH_TIMEOUT=value))

    def test_read_only_defaults_and_parses(self):
        assert load_settings(base_env()).read_only is False
        assert load_settings(base_env(DISPATCH_READ_ONLY="true")).read_only is True
        assert load_settings(base_env(DISPATCH_READ_ONLY="0")).read_only is False

    def test_max_rows(self):
        assert load_settings(base_env()).max_rows == 100
        assert load_settings(base_env(DISPATCH_MAX_ROWS="250")).max_rows == 250
        assert load_settings(base_env(DISPATCH_MAX_ROWS="  7 ")).max_rows == 7

    @pytest.mark.parametrize("value", ["0", "-1", "abc"])
    def test_invalid_max_rows_raises(self, value):
        with pytest.raises(RuntimeError, match="DISPATCH_MAX_ROWS"):
            load_settings(base_env(DISPATCH_MAX_ROWS=value))

    def test_api_token_is_not_in_repr(self):
        settings = load_settings(base_env(DISPATCH_API_TOKEN="super-secret"))
        assert "super-secret" not in repr(settings)


class TestEnvBool:
    def test_unset_returns_default(self):
        assert env_bool("NOPE", {}, True) is True
        assert env_bool("NOPE", {}, False) is False

    def test_blank_returns_default(self):
        assert env_bool("NOPE", {"NOPE": ""}, True) is True


def test_settings_frozen():
    s = load_settings(base_env())
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.url = "other"  # type: ignore[misc]
