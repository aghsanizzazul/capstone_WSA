"""Odoo 19 XML-RPC client with timeout, retry, and read-only query helpers."""

from __future__ import annotations

import http.client
import os
import socket
import time
import urllib.error
import xmlrpc.client
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


class OdooError(Exception):
    """Base exception for Odoo client errors."""


class OdooConfigError(OdooError):
    """Raised when required Odoo environment variables are missing or invalid."""


class OdooConnectionError(OdooError):
    """Raised when the Odoo server cannot be reached or times out."""


class OdooAuthError(OdooError):
    """Raised when Odoo authentication fails (wrong DB, user, or API key)."""


class OdooQueryError(OdooError):
    """Raised when an Odoo XML-RPC model query fails."""


class _TimeoutTransport(xmlrpc.client.Transport):
    """HTTP XML-RPC transport with configurable socket timeout."""

    def __init__(self, timeout: float = 15.0) -> None:
        super().__init__()
        self.timeout = timeout

    def make_connection(self, host: Any) -> http.client.HTTPConnection:
        conn = super().make_connection(host)
        conn.timeout = self.timeout
        return conn


class _TimeoutSafeTransport(xmlrpc.client.SafeTransport):
    """HTTPS XML-RPC transport with configurable socket timeout."""

    def __init__(self, timeout: float = 15.0) -> None:
        super().__init__()
        self.timeout = timeout

    def make_connection(self, host: Any) -> http.client.HTTPSConnection:
        conn = super().make_connection(host)
        conn.timeout = self.timeout
        return conn


@dataclass(frozen=True)
class OdooConfig:
    """Connection settings loaded from environment variables."""

    url: str
    db: str
    user: str
    api_key: str

    @classmethod
    def from_env(cls, env_path: Path | None = None) -> "OdooConfig":
        """Load Odoo credentials from .env and environment variables."""
        if env_path is None:
            env_path = Path(__file__).resolve().parent.parent / ".env"
        load_dotenv(dotenv_path=env_path, override=True)

        url = (os.getenv("ODOO_URL") or "").strip().rstrip("/")
        db = (os.getenv("ODOO_DB") or "").strip()
        user = (os.getenv("ODOO_USER") or "").strip()
        api_key = (os.getenv("ODOO_API_KEY") or "").strip()

        missing = [
            name
            for name, val in [
                ("ODOO_URL", url),
                ("ODOO_DB", db),
                ("ODOO_USER", user),
                ("ODOO_API_KEY", api_key),
            ]
            if not val
        ]
        if missing:
            raise OdooConfigError(
                f"Variabel environment belum lengkap: {', '.join(missing)}. "
                f"Pastikan file .env sudah dibuat dari .env.example dan diisi lengkap."
            )

        if not (url.startswith("http://") or url.startswith("https://")):
            raise OdooConfigError(
                "ODOO_URL harus diawali http:// atau https:// (contoh: http://localhost:8069)."
            )

        return cls(url=url, db=db, user=user, api_key=api_key)


class OdooClient:
    """Read-only XML-RPC client for local Odoo 19 Community."""

    def __init__(
        self,
        config: OdooConfig | None = None,
        timeout: float = 15.0,
        max_retries: int = 2,
        retry_delay: float = 1.0,
    ) -> None:
        self.config = config or OdooConfig.from_env()
        self.timeout = timeout
        self.max_retries = max_retries
        self.retry_delay = retry_delay
        self._uid: int | None = None
        self._common = self._build_proxy(f"{self.config.url}/xmlrpc/2/common")
        self._models = self._build_proxy(f"{self.config.url}/xmlrpc/2/object")

    def _build_proxy(self, endpoint: str) -> xmlrpc.client.ServerProxy:
        transport = (
            _TimeoutSafeTransport(timeout=self.timeout)
            if endpoint.startswith("https://")
            else _TimeoutTransport(timeout=self.timeout)
        )
        return xmlrpc.client.ServerProxy(endpoint, transport=transport, allow_none=True)

    def _call_with_retry(self, func: Any, *args: Any, **kwargs: Any) -> Any:
        """Execute an XML-RPC call with retry for transient network errors."""
        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                return func(*args, **kwargs)
            except (
                ConnectionRefusedError,
                TimeoutError,
                socket.timeout,
                socket.gaierror,
                OSError,
                urllib.error.URLError,
                http.client.HTTPException,
                xmlrpc.client.ProtocolError,
            ) as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    time.sleep(self.retry_delay * (attempt + 1))
                    continue
                raise OdooConnectionError(
                    f"Tidak dapat terhubung ke server Odoo di {self.config.url}. "
                    f"Pastikan service Odoo sedang berjalan dan URL benar. Detail: {exc}"
                ) from exc
            except xmlrpc.client.Fault as exc:
                fault_msg = str(exc.faultString or exc)
                if "database" in fault_msg.lower() and "does not exist" in fault_msg.lower():
                    raise OdooAuthError(
                        f"Database '{self.config.db}' tidak ditemukan di server Odoo."
                    ) from exc
                raise OdooQueryError(
                    f"Odoo mengembalikan kesalahan XML-RPC (code {exc.faultCode}): {fault_msg}"
                ) from exc
        raise OdooConnectionError(f"Gagal menghubungi Odoo: {last_exc}")

    def get_version(self) -> dict[str, Any]:
        """Return Odoo server version metadata."""
        return self._call_with_retry(self._common.version)

    def authenticate(self, force: bool = False) -> int:
        """Authenticate using Odoo API key and return user ID."""
        if self._uid is not None and not force:
            return self._uid

        uid = self._call_with_retry(
            self._common.authenticate,
            self.config.db,
            self.config.user,
            self.config.api_key,
            {},
        )
        if not uid:
            raise OdooAuthError(
                "Autentikasi Odoo gagal. Periksa kembali ODOO_DB, ODOO_USER, "
                "dan ODOO_API_KEY di file .env."
            )
        self._uid = int(uid)
        return self._uid

    def execute_kw(
        self,
        model: str,
        method: str,
        args: list[Any] | None = None,
        kwargs: dict[str, Any] | None = None,
    ) -> Any:
        """Call models.execute_kw after ensuring authentication."""
        uid = self.authenticate()
        return self._call_with_retry(
            self._models.execute_kw,
            self.config.db,
            uid,
            self.config.api_key,
            model,
            method,
            args or [],
            kwargs or {},
        )

    def search_count(self, model: str, domain: list[Any] | None = None) -> int:
        """Count records matching domain for a given Odoo model."""
        return int(self.execute_kw(model, "search_count", [domain or []]))

    def fields_get(
        self,
        model: str,
        fields: list[str] | None = None,
        attributes: list[str] | None = None,
    ) -> dict[str, Any]:
        """Inspect available fields on an Odoo model via fields_get."""
        args = [fields] if fields is not None else []
        kwargs = {"attributes": attributes or ["string", "type"]}
        return self.execute_kw(model, "fields_get", args, kwargs)

    def search_read(
        self,
        model: str,
        domain: list[Any] | None = None,
        fields: list[str] | None = None,
        limit: int | None = None,
        offset: int = 0,
        order: str | None = None,
    ) -> list[dict[str, Any]]:
        """Read records with a restricted field list."""
        kwargs: dict[str, Any] = {}
        if fields is not None:
            kwargs["fields"] = fields
        if limit is not None:
            kwargs["limit"] = limit
        if offset:
            kwargs["offset"] = offset
        if order:
            kwargs["order"] = order
        return self.execute_kw(model, "search_read", [domain or []], kwargs)
