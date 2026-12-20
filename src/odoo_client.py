"""Read-only Odoo 19 JSON-2 API client (Bearer API key).

Endpoint: POST {ODOO_URL}/json/2/<model>/<method>
Headers : Authorization: bearer <ODOO_API_KEY>, X-Odoo-Database: <ODOO_DB>

Credentials come from st.secrets (local: .streamlit/secrets.toml; Streamlit
Community Cloud: app Settings -> Secrets). They are never printed, logged,
or included in exception messages.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Any

import requests

# Only methods that never modify data may be called through this client.
READ_ONLY_METHODS = frozenset({"search", "search_read", "search_count", "read", "fields_get"})
SECRET_KEYS = ("ODOO_URL", "ODOO_DB", "ODOO_API_KEY")


class OdooError(Exception):
    """Base exception for Odoo client errors."""


class OdooConfigError(OdooError):
    """Secrets are missing or invalid."""


class OdooConnectionError(OdooError):
    """The Odoo server cannot be reached or timed out."""


class OdooAuthError(OdooError):
    """Authentication failed (wrong database or API key) or access denied."""


class OdooQueryError(OdooError):
    """Odoo returned an error for a model method call."""


def _read_secret(name: str) -> str:
    """st.secrets first; plain process environment as fallback (CI / tests)."""
    try:
        import streamlit as st

        if name in st.secrets:
            return str(st.secrets[name]).strip()
    except Exception:  # noqa: BLE001 - no secrets.toml, or streamlit not running
        pass
    return (os.environ.get(name) or "").strip()


@dataclass(frozen=True)
class OdooConfig:
    url: str
    db: str
    api_key: str = field(repr=False)

    @classmethod
    def from_secrets(cls) -> "OdooConfig":
        url, db, key = (_read_secret(k) for k in SECRET_KEYS)
        missing = [n for n, v in zip(SECRET_KEYS, (url, db, key)) if not v]
        if missing:
            raise OdooConfigError(
                f"Secrets belum lengkap: {', '.join(missing)}. Isi .streamlit/secrets.toml "
                "(lokal) atau Settings -> Secrets (Streamlit Cloud)."
            )
        if not url.startswith(("http://", "https://")):
            raise OdooConfigError("ODOO_URL harus diawali https://.")
        return cls(url=url.rstrip("/"), db=db, api_key=key)


class OdooClient:
    """Minimal read-only client for the Odoo 19 JSON-2 API."""

    def __init__(self, config: OdooConfig | None = None, timeout: float = 90.0, max_retries: int = 2) -> None:
        self.config = config or OdooConfig.from_secrets()
        self.timeout = timeout
        self.max_retries = max_retries
        self._session = requests.Session()
        self._session.headers.update(
            {
                "Content-Type": "application/json",
                "Authorization": f"bearer {self.config.api_key}",
                "X-Odoo-Database": self.config.db,
            }
        )

    def call(self, model: str, method: str, **params: Any) -> Any:
        if method not in READ_ONLY_METHODS:
            raise OdooQueryError(f"Metode '{method}' tidak diizinkan (klien read-only).")
        endpoint = f"{self.config.url}/json/2/{model}/{method}"
        for attempt in range(self.max_retries + 1):
            try:
                resp = self._session.post(endpoint, json=params, timeout=self.timeout)
            except (requests.ConnectionError, requests.Timeout) as exc:
                if attempt < self.max_retries:
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise OdooConnectionError(f"Server Odoo tidak dapat dijangkau ({type(exc).__name__}).") from None
            if resp.status_code == 200:
                return resp.json()
            if resp.status_code in (502, 503, 504) and attempt < self.max_retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            self._raise_for_status(resp, f"{model}.{method}")
        raise OdooConnectionError("Gagal menghubungi Odoo.")

    @staticmethod
    def _raise_for_status(resp: requests.Response, where: str) -> None:
        try:
            body = resp.json()
            message = f"{body.get('name') or ''} {str(body.get('message') or '')[:300]}".strip()
        except ValueError:
            message = ""
        if resp.status_code == 401:
            raise OdooAuthError("Autentikasi Odoo gagal: periksa ODOO_DB dan ODOO_API_KEY.")
        if resp.status_code == 403:
            raise OdooAuthError(f"Akses ditolak untuk {where}: user API tidak punya hak baca.")
        raise OdooQueryError(f"Odoo error HTTP {resp.status_code} pada {where}: {message}".strip())

    def search_read(
        self,
        model: str,
        domain: list[Any] | None = None,
        fields: list[str] | None = None,
        limit: int | None = None,
        offset: int = 0,
        order: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"domain": domain or []}
        if fields is not None:
            params["fields"] = fields
        if limit is not None:
            params["limit"] = limit
        if offset:
            params["offset"] = offset
        if order:
            params["order"] = order
        if context:
            params["context"] = context
        return self.call(model, "search_read", **params)

    def search_count(self, model: str, domain: list[Any] | None = None) -> int:
        return int(self.call(model, "search_count", domain=domain or []))

    def fields_get(self, model: str, attributes: list[str] | None = None) -> dict[str, Any]:
        return self.call(model, "fields_get", attributes=attributes or ["string", "type"])
