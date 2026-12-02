"""Data update coordinator for Digi Romania."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.http.auth import async_sign_path
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .api import DigiApiClient, DigiError, DigiReauthRequired
from .const import (
    CONF_BASE_URL, CONF_COOKIES, CONF_HISTORY_LIMIT, DEFAULT_HISTORY_LIMIT, DEFAULT_SCAN_INTERVAL, DOMAIN,
    EVENT_INVOICE_PAID, EVENT_NEW_INVOICE, INVOICE_VIEW_URL, PAY_URL,
)
from .models import DigiData

_LOGGER = logging.getLogger(__name__)


class DigiDataCoordinator(DataUpdateCoordinator[DigiData]):
    """Polls Digi My Account invoices on a schedule."""

    config_entry: ConfigEntry

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, client: DigiApiClient) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=DEFAULT_SCAN_INTERVAL,
        )
        self.client = client
        self._history_limit = entry.data.get(CONF_HISTORY_LIMIT, DEFAULT_HISTORY_LIMIT)
        # fork: event bookkeeping + signed PDF links + PDF cache
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.known")
        self._known: dict[str, Any] | None = None
        self._signed: dict[str, tuple[str, datetime]] = {}
        self._pdf_cache: dict[str, bytes] = {}
        # Resume the persisted session so a restart doesn't force a re-login.
        client.import_cookies(entry.data.get(CONF_COOKIES))

    async def _async_update_data(self) -> DigiData:
        try:
            data = await self.client.async_fetch_data(self._history_limit)
        except DigiReauthRequired as err:
            # The session died; 2FA blocks a silent re-login, so prompt re-auth.
            raise ConfigEntryAuthFailed(str(err)) from err
        except DigiError as err:
            raise UpdateFailed(str(err)) from err

        self._persist_cookies()
        await self._fire_events(data)
        return data

    # ---- fork additions ---------------------------------------------------------------------
    def _base_url(self) -> str:
        base = self.config_entry.options.get(CONF_BASE_URL)
        if base:
            return base
        try:
            return get_url(self.hass, prefer_external=True, allow_cloud=False)
        except NoURLAvailableError:
            return ""

    def pdf_link(self, invoice: dict[str, Any] | None) -> str | None:
        """Signed Home Assistant link to the invoice PDF (works without a Digi login; 30 days)."""
        if not invoice or not invoice.get("invoice_id") or not invoice.get("pdf_url"):
            return None
        key, now = str(invoice["invoice_id"]), dt_util.utcnow()
        cached = self._signed.get(key)
        if cached and now - cached[1] < timedelta(days=7):
            return cached[0]
        path = INVOICE_VIEW_URL.format(entry_id=self.config_entry.entry_id, invoice_id=key)
        url = self._base_url() + async_sign_path(self.hass, path, timedelta(days=30), use_content_user=True)
        self._signed[key] = (url, now)
        return url

    def find_invoice(self, invoice_id: str) -> dict[str, Any] | None:
        for a in (self.data.invoices_by_address.values() if self.data else []):
            for inv in a.history:
                if str(inv.get("invoice_id")) == invoice_id:
                    return inv
        return None

    async def async_get_pdf(self, invoice_id: str) -> bytes:
        if invoice_id not in self._pdf_cache:
            inv = self.find_invoice(invoice_id)
            if not inv or not inv.get("pdf_url"):
                raise KeyError(invoice_id)
            self._pdf_cache[invoice_id] = await self.client.download_pdf(inv["pdf_url"])
        return self._pdf_cache[invoice_id]

    async def _fire_events(self, data: DigiData) -> None:
        if self._known is None:
            self._known = await self._store.async_load() or {}
        first = not self._known
        seen = dict(self._known.get("invoices", {}))
        for a in data.invoices_by_address.values():
            for inv in a.history:
                iid = str(inv.get("invoice_id"))
                unpaid = (inv.get("rest") or 0) > 0 or "neach" in (inv.get("status") or "").lower()
                if not first and iid not in seen:
                    self.hass.bus.async_fire(EVENT_NEW_INVOICE, {
                        "entry_id": self.config_entry.entry_id, "address": a.address,
                        "number": inv.get("invoice_number") or iid, "date": inv.get("issue_date"),
                        "due_date": inv.get("due_date"), "amount": inv.get("amount"), "unpaid": unpaid,
                        "pdf_url": self.pdf_link(inv), "pay_url": PAY_URL})
                elif not first and seen.get(iid) is True and not unpaid:
                    self.hass.bus.async_fire(EVENT_INVOICE_PAID, {
                        "entry_id": self.config_entry.entry_id, "address": a.address,
                        "number": inv.get("invoice_number") or iid, "amount": inv.get("amount")})
                seen[iid] = unpaid
        self._known = {"invoices": seen}
        await self._store.async_save(self._known)

    def _persist_cookies(self) -> None:
        """Save the rotated cookie jar so the session survives restarts."""
        cookies = self.client.export_cookies()
        if cookies and cookies != self.config_entry.data.get(CONF_COOKIES):
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                data={**self.config_entry.data, CONF_COOKIES: cookies},
            )
