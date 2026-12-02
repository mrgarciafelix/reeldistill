"""API keys: kept in the OS credential store (Windows Credential Manager, macOS Keychain), never in a config file.

Where no credential store is available (headless Linux), keys go to a file only the current user can read.
Runs get the key through their environment, under the variable name the config expects.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path

from ..store import read_json, write_json

log = logging.getLogger("reeldistill.server")

SERVICE = "ReelDistill"
ENV_NAMES = {"gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
ALT_ENV = {"gemini": ["GOOGLE_API_KEY"]}


class KeyStore:
    def __init__(self, fallback_file: Path):
        self.fallback_file = Path(fallback_file)
        self._lock = threading.Lock()
        self._backend = self._pick_backend()

    @staticmethod
    def _pick_backend():
        if os.environ.get("REELDISTILL_KEYSTORE") == "file":
            return None
        try:
            import keyring
            from keyring.backends import fail

            kr = keyring.get_keyring()
            if isinstance(kr, fail.Keyring) or "fail" in type(kr).__module__ or "null" in type(kr).__module__:
                return None
            return kr
        except Exception as exc:  # pragma: no cover - depends on the machine
            log.info("No OS credential store (%s); using a private file.", exc)
            return None

    @property
    def backend_name(self) -> str:
        """Where keys live, in words for the interface."""
        if not self._backend:
            return "a private file in the app's data folder"
        name = type(self._backend).__name__
        module = type(self._backend).__module__
        if "Windows" in module or name == "WinVaultKeyring":
            return "Windows Credential Manager"
        if "macOS" in module or "OS_X" in module:
            return "the macOS Keychain"
        if "SecretService" in module or "libsecret" in module.lower():
            return "your system keyring"
        return name

    # -- file fallback -------------------------------------------------------
    def _read_file(self) -> dict:
        return read_json(self.fallback_file, {}) or {}

    def _write_file(self, data: dict) -> None:
        write_json(self.fallback_file, data)
        try:
            os.chmod(self.fallback_file, 0o600)
        except OSError:
            pass

    # -- API -------------------------------------------------------------------
    def get(self, provider: str) -> str:
        with self._lock:
            if self._backend is not None:
                try:
                    return self._backend.get_password(SERVICE, provider) or ""
                except Exception as exc:
                    log.warning("Couldn't read the %s key from the credential store: %s", provider, exc)
            return str(self._read_file().get(provider) or "")

    def set(self, provider: str, key: str) -> None:
        with self._lock:
            if self._backend is not None:
                try:
                    self._backend.set_password(SERVICE, provider, key)
                    return
                except Exception as exc:
                    log.warning("Couldn't save to the credential store (%s); using a private file.", exc)
            data = self._read_file()
            data[provider] = key
            self._write_file(data)

    def delete(self, provider: str) -> None:
        with self._lock:
            if self._backend is not None:
                try:
                    self._backend.delete_password(SERVICE, provider)
                except Exception:
                    pass
            data = self._read_file()
            if provider in data:
                data.pop(provider)
                self._write_file(data)

    def from_env(self, provider: str) -> str:
        for name in [ENV_NAMES.get(provider, "")] + ALT_ENV.get(provider, []):
            if name and os.environ.get(name, "").strip():
                return os.environ[name].strip()
        return ""

    def resolve(self, provider: str) -> tuple[str, str]:
        """(key, source) where source is "saved", "environment" or ""."""
        key = self.get(provider)
        if key:
            return key, "saved"
        key = self.from_env(provider)
        return (key, "environment") if key else ("", "")

    def env_for_runs(self) -> dict[str, str]:
        env = {}
        for provider, name in ENV_NAMES.items():
            key, _ = self.resolve(provider)
            if key:
                env[name] = key
        return env


def mask(key: str) -> str:
    key = key or ""
    return (key[:4] + "…" + key[-4:]) if len(key) > 10 else ("•" * len(key))
