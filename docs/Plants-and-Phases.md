# Plants and Phases

## Plant fields

| Field | Example | Note |
|---|---|---|
| **Strain** | `Gelato #41` | device name of the plant |
| **Breeder/Cutter** | `Seed Junky` | attribute `strain` (name kept for compatibility) |
| **Phenotype** | `Pheno #3` | attribute `phenotype` |
| **Expected flowering time** | `9` weeks | used for the expected harvest |

Edit them on the integration page: plant → **⋮ → Reconfigure**.

## Phases

| Phase | German | Note |
|---|---|---|
| `germination` | Keimung | default for plants from seed |
| `rooting` | Bewurzelung | default for cuttings |
| `vegetative` | Wachstum | |
| `mother` | Mutterpflanze | enables *take cuttings* |
| `flowering` | Blüte | starts the harvest countdown |
| `drying` | Trocknung | |
| `curing` | Curing | notifies you after the curing time (default 8 weeks) – see [Curing complete](#curing-complete) |
| `finished` | Abgeschlossen | |

Phases can be switched in any order.

## Changing the phase

- **Panel:** plant → *Change phase* (with date)
- **Dashboard:** the plant's phase select
- **Action:** `grow_tracker.set_phase` – see [Actions](Actions.md#set_phase)

A date in the past is allowed (e.g. if you enter the change later), but not before the start of the current phase.
To correct older entries, edit the phase history.

Changing the phase with the **same phase and a date** corrects the start date of the current phase.

## Locations

- **Panel:** plant → *Change location* (with date)
- **Action:** `grow_tracker.set_location` with the location **name** (case-insensitive) – see [Actions](Actions.md#set_location)
- When the location has an **area**, the plant's device is moved to that area.

## Counters

| Value | Calculated from |
|---|---|
| Days total | first entry of the phase history |
| Days / week in phase | start of the current phase |
| Days at location | start of the current location |
| Expected harvest | flowering start + expected flowering weeks (only while flowering) |
| Curing end | curing start + curing time (only while curing) |

All counters are updated at midnight.

## Curing complete

Every plant has a **curing time** (default **8 weeks**, set when adding or editing the plant; cuttings take it from
their mother). When a plant has been in phase *curing* for that long:

- Home Assistant shows a **notification** (bell in the sidebar) listing all plants whose curing is complete.
  Several plants are listed in one notification. If you dismiss it, it only comes back when another plant is done;
  it disappears by itself when no plant with completed curing is left in phase *curing*.
- The event `grow_tracker_curing_complete` is fired once per plant – e.g. for a push notification to your phone
  (see [Automations and Dashboards](Automations-and-Dashboards.md)).
- The panel shows *done ✓* next to the days, and the plant details show the curing end.

The check runs at midnight, at startup and after every change. A plant that leaves curing and enters it again is
notified again after its new curing time.

## Correcting the history

Phase and location history can be edited in the panel – see [Sidebar Panel](Sidebar-Panel.md#editing-histories).
Changing the first phase entry changes *days total*; changing the flowering start changes the expected harvest.

---

[← Documentation overview](README.md)
