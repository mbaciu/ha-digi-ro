"""Fork addition: serves Digi invoice PDFs through Home Assistant (auth or signed link)."""
from __future__ import annotations

from http import HTTPStatus

from aiohttp import web

from homeassistant.components.http import HomeAssistantView

from .api import DigiError
from .const import DOMAIN, PAY_URL


class DigiInvoiceView(HomeAssistantView):
    url = "/api/digi_ro/{entry_id}/invoice/{invoice_id}"
    name = "api:digi_ro:invoice"
    requires_auth = True

    async def get(self, request: web.Request, entry_id: str, invoice_id: str) -> web.Response:
        hass = request.app["hass"]
        entry = hass.config_entries.async_get_entry(entry_id)
        coordinator = getattr(entry, "runtime_data", None) if entry and entry.domain == DOMAIN else None
        if coordinator is None:
            return web.Response(status=HTTPStatus.NOT_FOUND)
        try:
            pdf = await coordinator.async_get_pdf(invoice_id)
        except KeyError:
            return web.Response(status=HTTPStatus.NOT_FOUND)
        except DigiError:
            # the provider's own invoices / pay page instead of an error text
            raise web.HTTPFound(PAY_URL)
        inv = coordinator.find_invoice(invoice_id) or {}
        name = f"Digi-{inv.get('invoice_number') or invoice_id}.pdf"
        return web.Response(body=pdf, content_type="application/pdf",
                            headers={"Content-Disposition": f'inline; filename="{name}"',
                                     "Cache-Control": "private, max-age=86400"})
