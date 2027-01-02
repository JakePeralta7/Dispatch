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
            read_only=True,
            max_rows=100,
            ca_bundle=None,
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
        assert load_settings(base_env()).read_only is True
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

    def test_ca_bundle_default_none(self):
        assert load_settings(base_env()).ca_bundle is None

    def test_ca_bundle_from_ssl_cert_file(self, tmp_path):
        bundle = tmp_path / "ca.pem"
        bundle.write_text("pem")
        s = load_settings(base_env(SSL_CERT_FILE=str(bundle)))
        assert s.ca_bundle == str(bundle)

    def test_ca_bundle_dispatch_override_wins(self, tmp_path):
        override = tmp_path / "dispatch-ca.pem"
        fallback = tmp_path / "ssl-ca.pem"
        override.write_text("pem")
        fallback.write_text("pem")
        s = load_settings(base_env(DISPATCH_CA_BUNDLE=str(override), SSL_CERT_FILE=str(fallback)))
        assert s.ca_bundle == str(override)

    def test_ca_bundle_blank_dispatch_falls_back_to_ssl_cert_file(self, tmp_path):
        fallback = tmp_path / "ssl-ca.pem"
        fallback.write_text("pem")
        s = load_settings(base_env(DISPATCH_CA_BUNDLE="  ", SSL_CERT_FILE=str(fallback)))
        assert s.ca_bundle == str(fallback)

    def test_ca_bundle_blank_values_default_to_none(self, tmp_path):
        s = load_settings(base_env(DISPATCH_CA_BUNDLE="", SSL_CERT_FILE="   "))
        assert s.ca_bundle is None

    def test_ca_bundle_missing_file_raises_naming_dispatch_var(self, tmp_path):
        missing = tmp_path / "missing.pem"
        with pytest.raises(
            RuntimeError, match=r"DISPATCH_CA_BUNDLE.*does not exist or is not a file"
        ):
            load_settings(base_env(DISPATCH_CA_BUNDLE=str(missing)))

    def test_ca_bundle_missing_file_raises_naming_ssl_cert_file(self, tmp_path):
        missing = tmp_path / "missing.pem"
        with pytest.raises(RuntimeError, match=r"SSL_CERT_FILE.*does not exist or is not a file"):
            load_settings(base_env(SSL_CERT_FILE=str(missing)))

    def test_ca_bundle_directory_raises(self, tmp_path):
        with pytest.raises(
            RuntimeError, match=r"DISPATCH_CA_BUNDLE.*does not exist or is not a file"
        ):
            load_settings(base_env(DISPATCH_CA_BUNDLE=str(tmp_path)))

    def test_ca_bundle_rejects_missing_override_without_fallback(self, tmp_path):
        # explicit override is configured but invalid => fail closed (no fallback)
        missing = tmp_path / "missing.pem"
        fallback = tmp_path / "ssl-ca.pem"
        fallback.write_text("pem")
        with pytest.raises(RuntimeError, match=r"DISPATCH_CA_BUNDLE"):
            load_settings(base_env(DISPATCH_CA_BUNDLE=str(missing), SSL_CERT_FILE=str(fallback)))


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
