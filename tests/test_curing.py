"""Tests: Hinweis, wenn das Curing abgeschlossen ist."""

from __future__ import annotations

from typing import Any

from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    async_fire_time_changed,
)

from custom_components.grow_tracker.const import CURING_NOTIFICATION_ID, DOMAIN
from homeassistant.components import persistent_notification
from homeassistant.components.persistent_notification import (
    _async_get_or_create_notifications,
)
from homeassistant.config_entries import SOURCE_RECONFIGURE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .conftest import LOC_FLOWER, _location, _plant

# "Heute" ist in den Tests der 15.09.2026
DONE = "2026-07-20"  # 57 Tage – 8 Wochen erreicht
RUNNING = "2026-08-01"  # 45 Tage – noch nicht fertig


def _entry(*plants: dict[str, Any]) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        version=2,
        title="Grow Tracker",
        data={},
        subentries_data=[_location(LOC_FLOWER, "Glas", "curing"), *plants],
    )


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def _notification(hass: HomeAssistant) -> dict | None:
    return _async_get_or_create_notifications(hass).get(CURING_NOTIFICATION_ID)


def _curing_plant(plant_id: str, name: str, start: str, **data: Any) -> dict:
    return _plant(plant_id, name, phase="curing", start_date=start, location=LOC_FLOWER, **data)


async def test_notification_when_curing_complete(hass: HomeAssistant) -> None:
    events = async_capture_events(hass, "grow_tracker_curing_complete")
    entry = _entry(
        _curing_plant("a", "Gelato #1", DONE),
        _curing_plant("b", "Gelato #2", DONE),
        _curing_plant("c", "Zkittlez", RUNNING),
    )
    await _setup(hass, entry)

    note = _notification(hass)
    assert note is not None
    assert "Gelato #1" in note["message"] and "Gelato #2" in note["message"]
    assert "Zkittlez" not in note["message"]
    assert sorted(e.data["plant"] for e in events) == ["Gelato #1", "Gelato #2"]
    assert events[0].data["curing_weeks"] == 8

    state = hass.states.get(er.async_get(hass).async_get_entity_id("select", DOMAIN, "a_phase"))
    assert state.attributes["curing_complete"] is True
    assert state.attributes["curing_end"] == "2026-09-14"
    plants = entry.runtime_data.plants
    assert plants["c"].curing_complete is False
    assert plants["c"].curing_end.isoformat() == "2026-09-26"


async def test_completes_at_midnight_once(
    hass: HomeAssistant, frozen_today: FrozenDateTimeFactory
) -> None:
    events = async_capture_events(hass, "grow_tracker_curing_complete")
    entry = _entry(_curing_plant("c", "Zkittlez", RUNNING))
    await _setup(hass, entry)
    assert _notification(hass) is None

    frozen_today.move_to("2026-09-26 00:00:10+02:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _notification(hass) is not None
    assert len(events) == 1

    # Kein zweites Event – weder am nächsten Tag noch nach einem Neustart
    frozen_today.move_to("2026-09-27 00:00:10+02:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(events) == 1


async def test_dismissed_notification_stays_closed(
    hass: HomeAssistant, frozen_today: FrozenDateTimeFactory
) -> None:
    entry = _entry(_curing_plant("a", "Gelato #1", DONE), _curing_plant("c", "Zkittlez", RUNNING))
    await _setup(hass, entry)
    persistent_notification.async_dismiss(hass, CURING_NOTIFICATION_ID)

    # Nichts Neues fertig → bleibt geschlossen
    frozen_today.move_to("2026-09-16 00:00:10+02:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _notification(hass) is None

    # Weitere Pflanze fertig → kommt wieder, mit beiden Pflanzen
    frozen_today.move_to("2026-09-26 00:00:10+02:00")
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    message = _notification(hass)["message"]
    assert "Gelato #1" in message and "Zkittlez" in message


async def test_leaving_curing_dismisses_and_resets(hass: HomeAssistant) -> None:
    events = async_capture_events(hass, "grow_tracker_curing_complete")
    entry = _entry(_curing_plant("a", "Gelato #1", DONE))
    await _setup(hass, entry)
    assert _notification(hass) is not None

    entity_id = er.async_get(hass).async_get_entity_id("select", DOMAIN, "a_phase")
    await hass.services.async_call(
        DOMAIN, "set_phase", {"entity_id": entity_id, "phase": "finished"}, blocking=True
    )
    await hass.async_block_till_done()
    assert _notification(hass) is None
    assert "curing_notified" not in entry.runtime_data.plants["a"].data

    # Erneut ins Curing (rückwirkend fertig) → wieder ein Hinweis
    await hass.services.async_call(
        DOMAIN, "set_phase", {"entity_id": entity_id, "phase": "curing"}, blocking=True
    )
    await hass.async_block_till_done()
    assert len(events) == 1  # gerade erst gestartet → noch nicht fertig


@pytest.mark.parametrize(("weeks", "complete"), [(4, True), (12, False)])
async def test_custom_curing_weeks(hass: HomeAssistant, weeks: int, complete: bool) -> None:
    entry = _entry(_curing_plant("c", "Zkittlez", RUNNING, curing_weeks=weeks))
    await _setup(hass, entry)
    assert entry.runtime_data.plants["c"].curing_complete is complete
    assert (_notification(hass) is not None) is complete


async def test_reconfigure_curing_weeks_reaches_cuttings(
    hass: HomeAssistant, setup_entry: MockConfigEntry
) -> None:
    entity_id = er.async_get(hass).async_get_entity_id("select", DOMAIN, "plant_mother_phase")
    await hass.services.async_call(
        DOMAIN,
        "take_cuttings",
        {"entity_id": entity_id, "count": 1, "create_plants": True},
        blocking=True,
    )
    await hass.async_block_till_done()
    cutting = next(p for p in setup_entry.runtime_data.plants.values() if p.mother_id)
    assert cutting.curing_weeks == 8

    result = await hass.config_entries.subentries.async_init(
        (setup_entry.entry_id, "plant"),
        context={"source": SOURCE_RECONFIGURE, "subentry_id": "plant_mother"},
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {"name": "Mutter Gelato", "strain": "Gelato", "phenotype": "Pheno #3",
         "flower_weeks": 9, "curing_weeks": 6},
    )
    await hass.async_block_till_done()
    plants = setup_entry.runtime_data.plants
    assert plants["plant_mother"].curing_weeks == 6
    assert plants[cutting.subentry_id].curing_weeks == 6
