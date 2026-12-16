"""Encryption helpers for UI-owned settings secrets.

The bootstrap-only `DISPATCH_SETTINGS_KEY` (SecretStr, >=32 characters)
is never used directly as a Fernet key: the key material is derived as
`urlsafe_base64(sha256(secret.encode("utf-8")))`, giving Fernet a valid
32-byte key regardless of the input string length. Ciphertext is ASCII
Fernet token text; plaintext and key values are never logged.
"""

from __future__ import annotations

import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken
from pydantic import SecretStr


class SettingsCryptoError(Exception):
    """Base class for settings secret encryption/decryption failures."""


class SettingsKeyMissingError(SettingsCryptoError):
    """No bootstrap settings encryption key is configured."""


class SettingsSecretDecryptError(SettingsCryptoError):
    """Stored ciphertext could not be decrypted with the current key."""


def _raw_key(settings_key: str | SecretStr | None) -> str:
    if isinstance(settings_key, SecretStr):
        return settings_key.get_secret_value().strip()
    if isinstance(settings_key, str):
        return settings_key.strip()
    return ""


def derive_fernet_key(settings_key: str | SecretStr | None) -> bytes | None:
    """Derive the Fernet key, or None when the bootstrap key is unset."""
    raw = _raw_key(settings_key)
    if not raw:
        return None
    if len(raw) < 32:
        raise SettingsCryptoError("settings key must be at least 32 characters")
    digest = hashlib.sha256(raw.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def encrypt_secret(plaintext: str, settings_key: str | SecretStr | None) -> str:
    """Encrypt *plaintext*; raises SettingsKeyMissingError when key is unset."""
    key = derive_fernet_key(settings_key)
    if key is None:
        raise SettingsKeyMissingError("settings encryption key is not configured")
    token = Fernet(key).encrypt(plaintext.encode("utf-8"))
    return token.decode("ascii")


def decrypt_secret(ciphertext: str, settings_key: str | SecretStr | None) -> str:
    """Decrypt stored ciphertext; raises typed errors without leaking values."""
    key = derive_fernet_key(settings_key)
    if key is None:
        raise SettingsKeyMissingError("settings encryption key is not configured")
    try:
        plaintext = Fernet(key).decrypt(ciphertext.encode("ascii"))
    except (InvalidToken, ValueError, UnicodeError) as exc:
        raise SettingsSecretDecryptError("stored secret could not be decrypted") from exc
    try:
        return plaintext.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SettingsSecretDecryptError("stored secret is not valid UTF-8") from exc
