"""Fork addition: Digi payment due / overdue per address."""
from __future__ import annotations

from datetime import date
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, PAY_URL
from .coordinator import DigiDataCoordinator
from .sensor import _next_due, _unpaid


async def async_setup_entry(hass, entry, async_add_entities):
    coordinator: DigiDataCoordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def _add_new() -> None:
        data = coordinator.data
        if not data:
            return
        new = []
        for key in data.invoices_by_address:
            if key not in known:
                known.add(key)
                new += [DigiPaymentDue(coordinator, entry, key), DigiOverdue(coordinator, entry, key)]
        if new:
            async_add_entities(new)

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


class _Base(CoordinatorEntity[DigiDataCoordinator], BinarySensorEntity):
    _attr_has_entity_name = True

    def __init__(self, coordinator, entry, address_key: str, key: str) -> None:
        super().__init__(coordinator)
        self._address_key = address_key
        self._attr_unique_id = f"{entry.entry_id}_{address_key}_{key}"
        self._attr_translation_key = key
        address = coordinator.data.invoices_by_address[address_key].address
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"{entry.entry_id}_{address_key}")},
                                            name=f"Digi — {address}")

    @property
    def _address(self):
        return self.coordinator.data.invoices_by_address.get(self._address_key) if self.coordinator.data else None

    @property
    def available(self) -> bool:
        return super().available and self._address is not None


class DigiPaymentDue(_Base):
    _attr_icon = "mdi:cash-alert"

    def __init__(self, c, e, k):
        super().__init__(c, e, k, "payment_due")

    @property
    def is_on(self) -> bool:
        a = self._address
        return bool(a and a.unpaid_total > 0)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        a = self._address
        if not a:
            return {"pay_url": PAY_URL}
        nd = _next_due(a)
        unpaid = sorted(_unpaid(a), key=lambda i: i.get("due_date") or "")
        first = unpaid[0] if unpaid else None
        return {"pay_url": PAY_URL, "amount": a.unpaid_total, "due_date": nd.isoformat() if nd else None,
                "overdue": bool(nd and nd < date.today()),
                "invoice": (first or {}).get("invoice_number"),
                "pdf_url": self.coordinator.pdf_link(first) if first else self.coordinator.pdf_link(a.latest)}

    _unrecorded_attributes = frozenset({"pdf_url"})


class DigiOverdue(_Base):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, c, e, k):
        super().__init__(c, e, k, "overdue")

    @property
    def is_on(self) -> bool:
        a = self._address
        nd = _next_due(a) if a else None
        return bool(nd and nd < date.today())
