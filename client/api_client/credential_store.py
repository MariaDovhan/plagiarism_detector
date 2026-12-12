"""Secure refresh-token persistence in Windows Credential Manager via Python keyring."""

from __future__ import annotations

import logging

import keyring
from keyring.errors import KeyringError, PasswordDeleteError

logger = logging.getLogger(__name__)

DEFAULT_KEYRING_SERVICE = "PlagiarismDetectorDesktop"
DEFAULT_KEYRING_ACCOUNT = "refresh_token"


class CredentialStore:
    """
    Stores and retrieves ONLY the long-lived refresh token in the OS credential vault
    (Windows Credential Manager on Windows). Short-lived JWT access tokens stay strictly in RAM.
    """

    def __init__(
        self,
        service_name: str = DEFAULT_KEYRING_SERVICE,
        account_name: str = DEFAULT_KEYRING_ACCOUNT,
    ) -> None:
        self.service_name = service_name
        self.account_name = account_name

    def save_refresh_token(self, refresh_token: str) -> bool:
        """Persist refresh token in Windows Credential Manager."""
        if not refresh_token:
            return False
        try:
            keyring.set_password(self.service_name, self.account_name, refresh_token)
            return True
        except KeyringError as exc:
            logger.warning("Could not store refresh token in OS keyring: %s", exc)
            return False

    def load_refresh_token(self) -> str | None:
        """Read stored refresh token from Windows Credential Manager, or None if absent."""
        try:
            token = keyring.get_password(self.service_name, self.account_name)
            return token.strip() if token and token.strip() else None
        except KeyringError as exc:
            logger.warning("Could not read refresh token from OS keyring: %s", exc)
            return None

    def delete_refresh_token(self) -> None:
        """Delete refresh token from Windows Credential Manager on logout or expiration."""
        try:
            keyring.delete_password(self.service_name, self.account_name)
        except PasswordDeleteError:
            pass
        except KeyringError as exc:
            logger.warning("Could not delete refresh token from OS keyring: %s", exc)
