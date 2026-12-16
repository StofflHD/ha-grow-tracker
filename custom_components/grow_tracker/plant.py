"""Eine Pflanze: Phasen, Standorte, Notizen und Stecklinge."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import MappingProxyType
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from homeassistant.components.logbook import async_log_entry
from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from .const import (
    CONF_CURING_WEEKS,
    CONF_FLOWER_WEEKS,
    CONF_LOCATION,
    CONF_LOGGED_CUTTING,
    CONF_MOTHER,
    CONF_MOTHER_NAME,
    CONF_PHASE,
    CONF_PHENOTYPE,
    CONF_START_DATE,
    CONF_STRAIN,
    DEFAULT_CURING_WEEKS,
    DEFAULT_FLOWER_WEEKS,
    DOMAIN,
    EVENT_CUTTINGS_TAKEN,
    EVENT_LOCATION_CHANGED,
    EVENT_NOTE_ADDED,
    EVENT_PHASE_CHANGED,
    MAX_NOTES,
    PHASE_CURING,
    PHASE_FLOWERING,
    PHASE_GERMINATION,
    PHASE_MOTHER,
    PHASE_ROOTING,
    PHASES,
    SUBENTRY_PLANT,
)

if TYPE_CHECKING:
    from .hub import GrowHub, GrowLocation


class GrowPlant:
    def __init__(
        self, hub: GrowHub, subentry: ConfigSubentry, data: dict[str, Any] | None
    ) -> None:
        self.hub = hub
        self.hass = hub.hass
        self.subentry = subentry
        self.subentry_id = subentry.subentry_id
        self.phase_entity_id: str | None = None
        self.location_entity_id: str | None = None
        self.data: dict[str, Any] = data or self._initial_data()
        self.data.setdefault("notes", [])
        self.data.setdefault("cuttings", [])
        self.data.setdefault("locations", [])
        # Notizen aus älteren Versionen haben noch keine ID (nötig zum Bearbeiten)
        for note in self.data["notes"]:
            note.setdefault("id", uuid4().hex)

    def _initial_data(self) -> dict[str, Any]:
        cfg = self.subentry.data
        start = cfg.get(CONF_START_DATE) or _today().isoformat()
        phase = cfg.get(CONF_PHASE) or (
            PHASE_ROOTING if cfg.get(CONF_MOTHER) else PHASE_GERMINATION
        )
        locations = []
        if cfg.get(CONF_LOCATION):
            locations.append({"location": cfg[CONF_LOCATION], "start": start})
        return {
            "history": [{"phase": phase, "start": start}],
            "locations": locations,
            "notes": [],
            "cuttings": [],
        }

    # --- Konfiguration ---------------------------------------------------

    @property
    def name(self) -> str:
        return self.subentry.title

    @property
    def strain(self) -> str | None:
        """Breeder/Cutter (Schlüssel heißt aus Kompatibilität weiter "strain")."""
        return self.subentry.data.get(CONF_STRAIN) or None

    @property
    def phenotype(self) -> str | None:
        return self.subentry.data.get(CONF_PHENOTYPE) or None

    @property
    def flower_weeks(self) -> int:
        return int(self.subentry.data.get(CONF_FLOWER_WEEKS, DEFAULT_FLOWER_WEEKS))

    # --- Mutter / Stecklinge --------------------------------------------

    @property
    def mother_id(self) -> str | None:
        return self.subentry.data.get(CONF_MOTHER)

    @property
    def mother_name(self) -> str | None:
        if not self.mother_id:
            return None
        mother = self.hub.plants.get(self.mother_id)
        return mother.name if mother else self.subentry.data.get(CONF_MOTHER_NAME)

    @property
    def origin(self) -> str:
        return "cutting" if self.mother_id else "seed"

    @property
    def cuttings_log(self) -> list[dict[str, Any]]:
        return self.data["cuttings"]

    @property
    def cuttings_taken(self) -> int:
        return sum(item["count"] for item in self.cuttings_log)

    @property
    def logged_cutting(self) -> bool:
        """Über take_cuttings angelegt – zählt im Schnitt-Protokoll der Mutter."""
        data = self.subentry.data
        if CONF_LOGGED_CUTTING in data:
            return bool(data[CONF_LOGGED_CUTTING])
        # Stecklinge aus Versionen ohne Markierung: "<Mutter> #<n>", Start in Bewurzelung
        mother_name = data.get(CONF_MOTHER_NAME)
        return bool(
            data.get(CONF_MOTHER)
            and mother_name
            and data.get(CONF_PHASE) == PHASE_ROOTING
            and self.subentry.title.startswith(f"{mother_name} #")
        )

    def children(self) -> list[GrowPlant]:
        return [p for p in self.hub.plants.values() if p.mother_id == self.subentry_id]

    async def async_set_history(self, kind: str, entries: list[dict[str, Any]]) -> None:
        """Phasen- oder Standort-Historie komplett ersetzen (Bearbeiten im Panel).

        Es werden bewusst keine Events ausgelöst – das ist eine Korrektur, kein Wechsel.
        """
        if kind == "phase":
            key, valid, target = "phase", set(PHASES), "history"
        elif kind == "location":
            key, valid, target = "location", set(self.hub.locations), "locations"
        else:
            raise ServiceValidationError(f"Unbekannte Historie: {kind}")
        if not entries:
            raise ServiceValidationError("Mindestens ein Eintrag ist nötig")

        today = _today()
        rows: list[tuple[date, str]] = []
        for entry in entries:
            start: date = entry["start"]
            value = entry["value"]
            if value not in valid:
                raise ServiceValidationError(f"Unbekannter Wert: {value}")
            if start > today:
                raise ServiceValidationError("Datum liegt in der Zukunft")
            rows.append((start, value))

        history: list[dict[str, str]] = []
        for start, value in sorted(rows, key=lambda row: row[0]):
            # Direkt aufeinanderfolgende gleiche Einträge zusammenfassen
            if history and history[-1][key] == value:
                continue
            history.append({key: value, "start": start.isoformat()})

        old_location = self.location_id
        self.data[target] = history
        if kind == "location" and self.location_id != old_location:
            self.async_sync_area()
        await self.hub.async_save_and_notify()

    async def async_set_cuttings_log(self, entries: list[dict[str, Any]]) -> None:
        """Schnitt-Protokoll komplett ersetzen (Bearbeiten im Panel)."""
        today = _today()
        log: list[dict[str, Any]] = []
        for entry in entries:
            cut_date: date = entry["date"]
            count = int(entry["count"])
            if cut_date > today:
                raise ServiceValidationError("Schnittdatum liegt in der Zukunft")
            if count < 1:
                raise ServiceValidationError("Anzahl muss mindestens 1 sein")
            log.append({"date": cut_date.isoformat(), "count": count})
        log.sort(key=lambda item: item["date"])
        self.data["cuttings"] = log
        await self.hub.async_save_and_notify()

    def remove_logged_cutting(self, cut_date: date) -> bool:
        """Einen Steckling aus dem Schnitt-Protokoll austragen.

        Bevorzugt den Eintrag vom Schnittdatum, sonst den jüngsten Eintrag.
        """
        log = self.cuttings_log
        candidates = [i for i in reversed(range(len(log))) if log[i]["count"] > 0]
        if not candidates:
            return False
        idx = next(
            (i for i in candidates if log[i]["date"] == cut_date.isoformat()), candidates[0]
        )
        log[idx]["count"] -= 1
        if log[idx]["count"] == 0:
            del log[idx]
        return True

    # --- Phasen ----------------------------------------------------------

    @property
    def history(self) -> list[dict[str, str]]:
        return self.data["history"]

    @property
    def phase(self) -> str:
        return self.history[-1]["phase"]

    @property
    def phase_start(self) -> date:
        return date.fromisoformat(self.history[-1]["start"])

    @property
    def grow_start(self) -> date:
        return date.fromisoformat(self.history[0]["start"])

    @property
    def days_total(self) -> int:
        return max((_today() - self.grow_start).days, 0)

    @property
    def days_in_phase(self) -> int:
        return max((_today() - self.phase_start).days, 0)

    @property
    def week_in_phase(self) -> int:
        return self.days_in_phase // 7 + 1

    @property
    def expected_harvest(self) -> date | None:
        if self.phase != PHASE_FLOWERING:
            return None
        return self.phase_start + timedelta(weeks=self.flower_weeks)

    @property
    def curing_weeks(self) -> int:
        return int(self.subentry.data.get(CONF_CURING_WEEKS, DEFAULT_CURING_WEEKS))

    @property
    def curing_end(self) -> date | None:
        """Ende des Curings (nur in der Phase Curing)."""
        if self.phase != PHASE_CURING:
            return None
        return self.phase_start + timedelta(weeks=self.curing_weeks)

    @property
    def curing_complete(self) -> bool:
        end = self.curing_end
        return end is not None and _today() >= end

    def phase_durations(self) -> dict[str, int]:
        return _durations(self.history, "phase")

    # --- Standort --------------------------------------------------------

    @property
    def location_history(self) -> list[dict[str, str]]:
        return self.data["locations"]

    @property
    def location_id(self) -> str | None:
        return self.location_history[-1]["location"] if self.location_history else None

    @property
    def location(self) -> GrowLocation | None:
        return self.hub.locations.get(self.location_id) if self.location_id else None

    @property
    def location_name(self) -> str | None:
        return self.location.name if self.location else None

    @property
    def location_start(self) -> date:
        if not self.location_history:
            return self.grow_start
        return date.fromisoformat(self.location_history[-1]["start"])

    @property
    def days_at_location(self) -> int:
        return max((_today() - self.location_start).days, 0)

    def location_history_named(self) -> list[dict[str, str]]:
        """Standort-Historie mit Namen statt IDs (für Attribute)."""
        return [
            {
                "location": (
                    loc.name
                    if (loc := self.hub.locations.get(item["location"]))
                    else "?"
                ),
                "start": item["start"],
            }
            for item in self.location_history
        ]

    # --- Aktionen --------------------------------------------------------

    async def async_set_phase(self, phase: str, start: date | None = None) -> None:
        if phase not in PHASES:
            raise ServiceValidationError(f"Unbekannte Phase: {phase}")
        if phase == self.phase and start is None:
            return

        old_phase = self.phase
        _apply_change(self.history, "phase", phase, start or _today())

        if phase != old_phase:
            self.hass.bus.async_fire(
                EVENT_PHASE_CHANGED,
                {
                    **self._event_base(),
                    "from_phase": old_phase,
                    "to_phase": phase,
                    "date": self.history[-1]["start"],
                },
            )
        await self.hub.async_save_and_notify()

    async def async_set_location(self, location_id: str, start: date | None = None) -> None:
        if location_id not in self.hub.locations:
            raise ServiceValidationError(f"Unbekannter Standort: {location_id}")
        if location_id == self.location_id and start is None:
            return

        old_name = self.location_name
        _apply_change(self.location_history, "location", location_id, start or _today())

        if old_name != self.location_name:
            self.hass.bus.async_fire(
                EVENT_LOCATION_CHANGED,
                {
                    **self._event_base(),
                    "from_location": old_name,
                    "to_location": self.location_name,
                    "date": self.location_history[-1]["start"],
                },
            )
            self.async_sync_area()
        await self.hub.async_save_and_notify()

    # --- Notizen ---------------------------------------------------------

    @property
    def notes(self) -> list[dict[str, Any]]:
        return self.data["notes"]

    def _note_fields(self, text: str, when: datetime) -> dict[str, Any]:
        """Phase, Standort und Tag passend zum Zeitpunkt der Notiz bestimmen."""
        day = when.date()
        location_id = _value_at(self.location_history, "location", day)
        location = self.hub.locations.get(location_id) if location_id else None
        return {
            "date": when.isoformat(timespec="minutes"),
            "location": location.name if location else None,
            "phase": _value_at(self.history, "phase", day) or self.phase,
            "day": max((day - self.grow_start).days, 0),
            "text": text,
        }

    def _sort_and_trim_notes(self) -> None:
        self.notes.sort(key=lambda note: _parse_note_date(note["date"]))
        del self.notes[:-MAX_NOTES]

    def _find_note(self, note_id: str) -> dict[str, Any]:
        for note in self.notes:
            if note.get("id") == note_id:
                return note
        raise ServiceValidationError(f"Unbekannte Notiz: {note_id}")

    async def async_add_note(self, text: str, when: datetime | None = None) -> None:
        live = when is None
        when = dt_util.now() if when is None else _validate_note_time(when)
        note = {"id": uuid4().hex, **self._note_fields(text, when)}
        self.notes.append(note)
        self._sort_and_trim_notes()

        self.hass.bus.async_fire(EVENT_NOTE_ADDED, {**self._event_base(), **note})
        # Logbuch kennt nur "jetzt" – nachgetragene Notizen dort nicht eintragen
        if live:
            async_log_entry(self.hass, self.name, text, DOMAIN, self.phase_entity_id)
        await self.hub.async_save_and_notify()

    async def async_update_note(self, note_id: str, text: str, when: datetime) -> None:
        note = self._find_note(note_id)
        if not text.strip():
            raise ServiceValidationError("Die Notiz darf nicht leer sein")
        note.update(self._note_fields(text, _validate_note_time(when)))
        self._sort_and_trim_notes()
        await self.hub.async_save_and_notify()

    async def async_delete_note(self, note_id: str) -> None:
        self.notes.remove(self._find_note(note_id))
        await self.hub.async_save_and_notify()

    async def async_take_cuttings(
        self,
        count: int,
        start: date | None = None,
        create_plants: bool = False,
        location_id: str | None = None,
    ) -> None:
        if self.phase != PHASE_MOTHER:
            raise ServiceValidationError(f"{self.name} ist keine Mutterpflanze")
        if location_id is not None and location_id not in self.hub.locations:
            raise ServiceValidationError(f"Unbekannter Standort: {location_id}")

        start = start or _today()
        self.cuttings_log.append({"date": start.isoformat(), "count": count})
        self.hass.bus.async_fire(
            EVENT_CUTTINGS_TAKEN,
            {
                **self._event_base(),
                "count": count,
                "date": start.isoformat(),
                "created_plants": create_plants,
            },
        )
        async_log_entry(
            self.hass, self.name, f"{count} cuttings taken", DOMAIN, self.phase_entity_id
        )
        await self.hub.async_save_and_notify()

        if not create_plants:
            return

        location_id = location_id or self.hub.default_cutting_location(self)
        number = len(self.children())
        entry = self.hub.entry

        # Alle Subentries anlegen, danach genau einmal neu laden
        self.hub.reload_pending = True
        for _ in range(count):
            number += 1
            data: dict[str, Any] = {
                CONF_MOTHER: self.subentry_id,
                CONF_MOTHER_NAME: self.name,
                CONF_LOGGED_CUTTING: True,
                CONF_PHASE: PHASE_ROOTING,
                CONF_START_DATE: start.isoformat(),
                CONF_FLOWER_WEEKS: self.flower_weeks,
                CONF_CURING_WEEKS: self.curing_weeks,
            }
            if location_id:
                data[CONF_LOCATION] = location_id
            if self.strain:
                data[CONF_STRAIN] = self.strain
            if self.phenotype:  # Klone haben denselben Phänotyp wie die Mutter
                data[CONF_PHENOTYPE] = self.phenotype
            self.hass.config_entries.async_add_subentry(
                entry,
                ConfigSubentry(
                    data=MappingProxyType(data),
                    subentry_type=SUBENTRY_PLANT,
                    title=f"{self.name} #{number}",
                    unique_id=None,
                ),
            )
        self.hass.config_entries.async_schedule_reload(entry.entry_id)

    @callback
    def async_sync_area(self) -> None:
        if self.location is not None:
            self.hub.async_set_device_area(self.subentry_id, self.location.area_id)

    def _event_base(self) -> dict[str, Any]:
        return {"plant": self.name, "plant_id": self.subentry_id}


def _apply_change(
    history: list[dict[str, str]], key: str, value: str, start: date
) -> None:
    """Neuen Eintrag anhängen oder Startdatum des aktuellen Eintrags korrigieren."""
    if history and history[-1][key] == value:
        if len(history) > 1 and start < date.fromisoformat(history[-2]["start"]):
            raise ServiceValidationError("Datum liegt vor dem vorherigen Eintrag")
        history[-1]["start"] = start.isoformat()
        return
    if history and start < date.fromisoformat(history[-1]["start"]):
        raise ServiceValidationError("Datum liegt vor dem aktuellen Eintrag")
    history.append({key: value, "start": start.isoformat()})


def _durations(history: list[dict[str, str]], key: str) -> dict[str, int]:
    result: dict[str, int] = {}
    for idx, item in enumerate(history):
        start = date.fromisoformat(item["start"])
        end = (
            date.fromisoformat(history[idx + 1]["start"])
            if idx + 1 < len(history)
            else _today()
        )
        result[item[key]] = result.get(item[key], 0) + max((end - start).days, 0)
    return result


def _today() -> date:
    return dt_util.now().date()


def _value_at(history: list[dict[str, str]], key: str, day: date) -> str | None:
    """Wert einer Historie an einem Tag (vor dem ersten Eintrag: erster Wert)."""
    value = history[0][key] if history else None
    for item in history:
        if date.fromisoformat(item["start"]) <= day:
            value = item[key]
    return value


def _validate_note_time(when: datetime) -> datetime:
    """Zeitzone ergänzen (lokale HA-Zeit) und Zeitpunkte in der Zukunft ablehnen."""
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt_util.get_default_time_zone())
    if when > dt_util.now() + timedelta(minutes=1):
        raise ServiceValidationError("Der Zeitpunkt der Notiz liegt in der Zukunft")
    return when


def _parse_note_date(value: str) -> datetime:
    parsed = dt_util.parse_datetime(value)
    return parsed if parsed is not None else datetime.min.replace(tzinfo=dt_util.UTC)
