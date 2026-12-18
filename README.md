# ConveyLinx Motor Control & Data Acquisition

A Windows desktop application for monitoring, controlling, and recording
diagnostic data from PulseRoller ConveyLinx-ERSC-E controllers directly over
Ethernet (Modbus TCP), without requiring a PLC.

> **Status:** All 12 phases complete — read-only Modbus TCP communication, a
> manufacturer-verified register map, engineering-unit measurement
> conversion, a full motor command architecture (validation, sequencing,
> acknowledgement), a background SQLite recording layer, live/historical
> GUI views (Dashboard, Motor Control, Live Trends, Live Data, Events,
> Test History, Controller Configuration), multi-worksheet Excel export,
> and a packaged Windows executable, all exercised against a simulated
> controller. A window-level **STOP ALL MOTORS** button stays visible
> regardless of which tab is selected. **No command has ever been sent to
> real hardware** — that requires an explicit, engineer-confirmed
> `hardware_commands_enabled=True` plus controlled testing on a safely
> isolated conveyor (Phase 5, completed by the engineer).

## Requirements

- Python 3.12+
- Windows (target platform for the packaged executable)

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Running

```powershell
.\.venv\Scripts\python.exe main.py
```

This launches a window with:
- A window-level **STOP ALL MOTORS** button, always visible above the tabs.
- A working **Dashboard** tab: a live overview table of every connected
  controller/motor (current, frequency, commanded speed, voltage,
  temperature, status, direction, faults), plus Start/Stop Recording
  controls with per-motor selection, independent of motor control.
- A working **Controller Configuration** tab: add a controller by IP/port/
  name/operating mode, assign per-motor names and installation orientation,
  edit the polling interval, and Connect/Disconnect/Remove — all persisted
  to `config.json` immediately.
- A working **Motor Control** tab: pick any currently-connected controller
  from a dropdown and control its start/stop, direction, speed, brake
  method, speed control method, and acceleration/deceleration.
- A working **Live Trends** tab: real-time PyQtGraph graphs (current,
  frequency, commanded speed, voltage, temperature) for a selected
  controller/motor, with a time-window selector, pause, and fault/command
  markers.
- A working **Live Data** tab: a continuously updating, filterable,
  sortable measurement table, capped at 2000 rows.
- A working **Events** tab: a unified, filterable, live log of fault
  activation/recovery, motor commands, and communication (connect/
  disconnect) events across every connected controller.
- A working **Test History** tab: reopen any past recording session,
  pick a recorded motor, and see aggregate performance statistics plus
  historical graphs and a filterable, downsampled data table —
  independent of whether any controller is currently connected. Its
  **"Export to Excel..."** button writes the whole selected session
  (every recorded sample, not just what's downsampled for display) to a
  multi-worksheet `.xlsx` workbook on a background thread.
## Testing

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

## Packaging a Windows executable (Phase 12)

```powershell
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm ConveyLinxMonitor.spec
```

Produces a single-file, windowed executable at `dist\ConveyLinxMonitor.exe`
(no console window, no installer required). `ConveyLinxMonitor.spec` is the
maintained, version-controlled build configuration (unlike `build/` and
`dist/`, which are regenerated output and gitignored). No hidden-import
workarounds were needed — PyInstaller's bundled hooks for PySide6,
pymodbus, pyqtgraph, numpy, and xlsxwriter already discover everything this
project actually imports; this was verified by building and then launching
the resulting executable directly (not just running the build step) to
confirm the window actually opens with no missing-module runtime errors.

The packaged exe reads/writes `config.json` and
`data\conveylinx_monitor.db` relative to its own working directory (see
`utilities/configuration.py`) — on Windows, double-clicking the exe sets
the working directory to the exe's own folder, so running it from any
writable location (the engineer's Desktop, a USB drive, etc.) is enough.
A **fresh** `config.json` always starts from `ApplicationConfig`'s safe
defaults (`hardware_commands_enabled = False`, no configured
controllers) — see the note below about why a previously-saved
`config.json` must never be committed to this repository.

## Reliability validation (Phase 12)

In addition to the automated test suite (214+ tests, run multiple times
in a row to catch flakiness), long-running behavior was validated
directly: a continuous 60-second run against the simulated controller at
a 20 ms polling interval (25x faster than the application's own 500 ms
default, as a stress test) — connecting, recording both motors, and
cleanly stopping/flushing/shutting down — produced 3000 polled snapshots,
6000 persisted measurement-sample rows (2 motors), and **zero** read
errors. This exercises the same code paths (`PollingManager` →
`ControllerSession` → `SessionManager` → `DatabaseManager`'s batched
writer) a real multi-hour recording would, just compressed in time.
Unbounded-memory-growth protection for genuinely long/unattended sessions
is enforced independently of that run's short duration:
`gui.live_table.LiveDataTable` (`MAX_ROWS = 2000`) and
`gui.event_log.EventLogTab` (`MAX_EVENTS = 5000`) cap their in-memory row
counts regardless of recording length, and `DatabaseManager.is_disk_space_low()`
is checked every snapshot during recording (`SessionManager._on_snapshot`)
to warn, rather than silently fail, as available disk space runs low.

## Project layout

```
conveylinx_monitor/
    communication/   Modbus TCP client, controller manager, register map
    control/         Motor command issuance, validation, sequencing
    acquisition/      Polling, unit conversion, fault decoding
    database/        SQLite schema, session management
    gui/             PySide6 windows and views
    reporting/       Statistics and Excel export
    utilities/       Logging and configuration
    tests/           Automated tests
```

## Safety notes

- **`config.json` is gitignored and must never be committed.** It is
  created/overwritten by the running application (`utilities/configuration.py`)
  and records whatever was last configured on that machine — including
  real controller IP addresses and, critically, the
  `hardware_commands_enabled` flag. A fresh checkout of this repository
  has no `config.json`, so `ApplicationConfig.load()` falls back to its
  safe defaults every time; this must stay true, since relying on a saved
  `config.json` would mean a repository clone could silently inherit a
  prior tester's `hardware_commands_enabled = True` state.
- `hardware_commands_enabled` defaults to `False` in
  `utilities/configuration.py` and is the **sole** gate in
  `control/command_manager.py` for whether a motor command is actually
  transmitted. It must not be set to `True` until the manufacturer's
  Modbus register definitions and the controller's operating mode are
  verified (done, see `communication/register_map.py`) and controlled
  testing has been performed on a safely isolated conveyor (Phase 5).
  **`simulation_mode` does NOT gate command transmission** — an earlier
  revision treated it as an alternate bypass, which was a bug (since it
  defaults to `True`, a controller IP pointed at real hardware would
  still receive real commands). It is now purely informational (GUI
  banner text).
- The controller currently in use is configured in **PLC I/O mode**. This
  has now been verified against the manufacturer's manual ("ConveyLinx
  ERSC Family Complete Guide 6.0_en", Chapter 10 "ERSC PLC Developer's
  Guide"): in this mode the controller's internal ZPA logic is suspended
  and the register map in `communication/register_map.py` applies. The
  application never changes a controller's operating mode automatically —
  per the manual, there is no "undo" for that action short of an
  Auto-Configuration procedure or a backup restore.
- Deployment is firmware 4.25 / hardware revision 8 (engineer-confirmed).
  This is below the firmware 4.27/5.07 threshold the manual requires for
  the Speed Control Method registers' "Slave Mode" (motor-mirroring) high
  byte — see `SLAVE_MODE_SPEED_CONTROL_SUPPORTED` in
  `communication/register_map.py`. That feature must not be used on this
  deployment; only independent open/closed-loop speed control applies.

## Communication layer (Phase 2)

- `communication/register_map.py` documents the full PLC I/O Mode input
  assembly (status/monitoring, base `4:1700`) and output assembly (motor
  commands, base `4:1800`), transcribed from the manual with page
  citations. Only the input assembly is used for reads today.
- `communication/modbus_client.py` is a blocking pymodbus TCP client
  wrapper: assembly reads (Phase 2) plus single-register writes (Phase 4),
  always targeting an individually-addressable module register rather than
  the Output Assembly's virtual base — see the register_map addressing
  notes for why that avoids clobbering unrelated registers.
- `communication/controller_manager.py` runs one background `QThread` per
  configured controller, polling the input assembly at the configured
  interval, with automatic reconnection and per-controller isolation (one
  unreachable controller never affects another).
- `communication/simulated_controller.py` runs a local Modbus TCP server
  for tests, so the communication layer can be exercised without real
  hardware. It must never be mistaken for a real controller connection.
  It builds the server directly from pymodbus's `SimDevice`/`SimData`
  simulator API (not the deprecated `ModbusDeviceContext`/
  `ModbusSequentialDataBlock` classes): pymodbus 3.16 builds its own
  internal copy of the register array exactly once, when the server
  starts, fully decoupled from whatever was used to construct it — the
  deprecated classes give no way to reach the array actually being
  served afterward. `SimDevice`'s `action` hook is the one pymodbus-
  provided mechanism that receives the real, live, served register list,
  so `set_register()`/`set_registers()` calls made after `start()` (to
  simulate a fault activating, a status changing, etc. on an
  already-connected controller) are queued and flushed into that list the
  next time the server processes any request.

## Acquisition layer (Phase 3)

- `acquisition/data_processor.py` converts a raw Input Assembly read into
  engineering units: motor current (A), frequency (Hz), calculated/sensor
  temperature (°C), module voltage (V), decoded rotation status
  (stopped/running CW/CCW/free-brake), and decoded motor/ConveyStop faults
  — all using the scaling factors and bit definitions verified in
  `register_map.py`. True mechanical motor speed (RPM) is **not** computed
  automatically: the deployed motors are **Itoh Denki PM486FP-55-797-D-024-P2**
  (confirmed against Itoh Denki's public catalog — see `DEPLOYED_MOTOR`),
  not Senergy, so the ConveyLinx manual's Senergy-specific "frequency/5"
  conversion does not apply, and no verified Itoh Denki equivalent exists
  yet (see `MECHANICAL_SPEED_CONVERSION_VERIFIED`). Frequency (Hz) is
  displayed instead, per the project's "do not assume frequency and speed
  are interchangeable" requirement. `estimate_mechanical_frequency_hz_senergy`
  remains available only for Senergy rollers, should any be mixed into the
  same system; it must not be used for the Itoh Denki motors here.
- `acquisition/polling_manager.py` wraps `communication.controller_manager.
  ControllerManager`, converting its raw per-controller reads into
  `ControllerSnapshot` objects and re-emitting them as Qt signals
  (`snapshot_ready`). GUI (Phase 7) and database recording (Phase 6) code
  should use this class rather than talking to `ControllerManager` or raw
  registers directly.

## Control layer (Phase 4)

- `control/motor_controller.py` issues start/stop, direction, speed, brake
  method, speed control method, and acceleration/deceleration commands for
  one motor port, and tracks the application's *commanded* (not
  necessarily yet achieved) state. Run/stop and direction share a single
  register (`*_motor_run_reverse`), so every write includes both bits to
  avoid clobbering the other. `installed_reversed` maps the engineer-facing
  logical Forward/Reverse onto the register's physical "configured
  direction" bit, per-motor, since that depends on how each roller is
  actually installed. **Deployment configuration (engineer-confirmed)**:
  brake method is Standard and speed control method is Open Loop — which
  matters because the acceleration/deceleration ramp registers are
  documented in milliseconds under Open Loop but motor *pulses* under
  Closed Loop; `set_acceleration_ms`/`set_deceleration_ms` assume Open Loop
  and are not valid if speed control method is ever changed to Closed
  Loop. The register's Slave Mode (high byte) is never written — see the
  firmware 4.25 limitation noted earlier.
- `control/command_validator.py` is pure, I/O-free validation: connection
  state, controller operating mode (must be PLC I/O), motor
  availability/digital-mode, active faults, configured speed/acceleration/
  deceleration limits, duplicate/no-op suppression, "must stop before
  reversing" (no manufacturer-documented support for live reversal was
  found), and — as a conservative, application-level choice rather than a
  documented hardware requirement — "must stop before changing speed
  control method".
- `control/command_manager.py` ties validation and transmission together
  per controller, classifying every attempt — including blocked and failed
  ones — as `BLOCKED` / `ACCEPTED` / `ACHIEVED` / `FAILED` / `TIMED_OUT`.
  **Safety gate**: no command is ever transmitted unless
  `hardware_commands_enabled` is explicitly `True` (the sole gate — see
  Safety notes above), checked before validation, so nothing reaches the
  wire otherwise. Only START/STOP are auto-escalated from
  ACCEPTED to ACHIEVED/TIMED_OUT (confirmed via the motor's decoded running
  state); direction and speed commands stay at ACCEPTED since neither can
  be automatically confirmed without inventing an assumption about
  CW/CCW-to-physical-direction mapping or an "actual speed" feedback
  register that doesn't exist — the engineer confirms those visually via
  the decoded rotation status and frequency (Dashboard, Phase 7).

## GUI

- `gui/controller_session.py` ties the acquisition layer (`PollingManager`,
  for status) and control layer (`CommandManager`, for commands) together
  into one `ControllerSession` per controller — constructed eagerly in
  `__init__` (not lazily on connect) so `command_manager` is always
  available the instant a session exists, avoiding a race where GUI code
  reacting to "session added" would otherwise see `None`.
  `ControllerSessionRegistry` owns every session for the whole application
  and exposes `stop_all_motors()`, used by the window-level Stop control.
- `gui/controller_settings.py`'s `ControllerConfigPanel` is the real
  Controller Configuration screen: add/remove controllers (IP, port, name,
  operating mode, per-motor names and installation orientation), connect/
  disconnect, and edit the global polling interval — all persisted to
  `config.json` immediately via `ApplicationConfig`. **Operating Mode
  defaults to "Unknown"**, not "PLC I/O": per the safety requirements, the
  app never assumes or changes a controller's mode, and
  `CommandValidator` blocks all commands until the engineer explicitly
  confirms "PLC I/O" here.
- `gui/motor_control.py`'s `MotorControlPanel` provides one motor port's
  controls — Start/Stop, Forward/Reverse, Speed (slider + spinbox +
  "Apply Speed"), Brake Method, Speed Control Method, and Acceleration/
  Deceleration (each with its own "Apply" button, per spec: nothing
  transmits while a slider is merely being dragged) — all routed through a
  `CommandManager`. A per-panel **"Enable Control"** checkbox must be
  checked before any of those become clickable (spec section 4); **Stop is
  intentionally exempt** from that gate and stays enabled whenever
  connected. `MotorControlView` combines a Left and Right panel.
  `MotorControlTab` lets the engineer pick any currently-connected
  controller from a dropdown (spec: "Support simultaneous monitoring of
  multiple controllers") and reads the shared `ControllerSessionRegistry`
  rather than owning its own connection.
- `gui/main_window.py` places a window-level **"STOP ALL MOTORS"** button
  above the `QTabWidget` (a sibling, not inside any tab), so it stays
  visible regardless of which tab is selected (spec section 3). It calls
  `registry.stop_all_motors()`, which requests Stop for every motor on
  every connected controller, independent of each panel's "Enable Control"
  gate.

## Database layer (Phase 6)

- `database/models.py` defines the SQLite schema (controllers, motors,
  recording_sessions, session_motor_selections, measurement_samples,
  motor_commands, motor_status_events, fault_events,
  communication_events) plus row dataclasses. `side` columns store
  `MotorSide` values as text; `controller_ip` is used as the natural key
  throughout, matching how the rest of the application already keys
  everything by IP address.
- `database/database_manager.py` is a background-thread SQLite writer
  (`threading.Thread` + `queue.Queue`, not `QThread`), batching commits by
  count or time interval, running in WAL mode, and monitoring free disk
  space. Writes are only ever durable once actually committed — a batch's
  `queue.task_done()` calls happen after the commit, not on dequeue, so
  `flush()` (which waits on `queue.join()`) cannot return before pending
  data is actually on disk.
- `database/session_manager.py` starts/stops recording sessions
  independent of motor control (spec section 8), listening to every
  `ControllerSession`'s live signals permanently but only persisting while
  a recording session is active, and only for the motors the engineer
  selected. Every measurement sample for a selected motor is recorded;
  status and fault events are recorded only on *change*, not every poll.

## Dashboard (Phase 7)

- `gui/dashboard.py`'s `DashboardTab` is the live overview: one row per
  connected controller/motor (current, frequency, commanded speed,
  voltage, temperature, status, direction, faults — faulted rows
  highlighted), plus the Start/Stop Recording controls and a multi-select
  list of motors to record. Recording works independent of any motor
  control "Enable Control" gate, and only ever saves data for the
  explicitly selected motors.

## Live Trends & Live Data (Phase 8)

- `gui/live_trends.py`'s `LiveTrendsTab` renders real-time PyQtGraph
  graphs (current, frequency, commanded speed reference, supply voltage,
  calculated/sensor temperature) for one selected controller/motor at a
  time, with a configurable display time window, a Pause control (which
  stops redrawing but never stops the underlying acquisition/recording),
  and vertical markers for fault activations and accepted commands.
  Controller temperature is deliberately **not** graphed: the verified
  register map has no distinct controller-temperature register, only a
  boolean `board_overheat` fault bit, which is already surfaced via the
  fault markers — graphing a fabricated value would violate the project's
  "do not invent data" requirement.
- `gui/live_table.py`'s `LiveDataTable` is a continuously updating,
  filterable, sortable measurement table across every connected
  controller/motor, capped at `MAX_ROWS = 2000` rows. Because the table is
  user-sortable, the row at visual index 0 is **not** reliably the oldest
  row once a column has been sorted — the row cap instead evicts by a
  monotonic insertion-sequence number stamped on each row, independent of
  display order. Its "Controller Temp" column is always `"N/A"` for the
  same reason noted above.

## Event Log & Fault Decoder (Phase 9)

- `acquisition/fault_decoder.py`'s `FaultDecoder` is the stateful layer on
  top of the already-decoded-per-snapshot fault bits
  (`acquisition.data_processor.decode_motor_status`/`decode_convey_stop`):
  it tracks activation/recovery *transitions* across successive
  snapshots, for both per-motor faults and controller-level ConveyStop
  reasons (the latter reported with `side=None`), one independent
  tracking state per controller. The very first snapshot seen for a given
  controller/side never produces a transition — there is nothing yet to
  compare against, so an already-active fault is surfaced as current
  state by the live views, not as a spurious "just activated" event.
- `gui/event_log.py`'s `EventLogTab` is a unified, filterable (by event
  type and free text), live, chronological log combining fault
  transitions (via `FaultDecoder`), motor commands, and communication
  (connect/disconnect) events for every connected controller —
  intentionally independent of database recording (spec section 8 keeps
  "recording" distinct from "monitoring"), mirroring the Dashboard/Live
  Trends/Live Data tabs. A command's `CommandRecord` is the same object
  re-emitted when START/STOP escalate from ACCEPTED to ACHIEVED/TIMED_OUT,
  so this view updates the existing row in place rather than inserting a
  duplicate, keyed by `id(record)`. Row eviction above `MAX_EVENTS = 5000`
  uses the same insertion-sequence approach as `LiveDataTable`, for the
  same reason.

## History Viewer & Statistics (Phase 10)

- `reporting/statistics.py` is pure, read-only aggregation over the
  Phase 6 database tables, computed in SQL against
  `DatabaseManager.query()`'s own short-lived connection (so reads never
  queue behind the background writer thread's pending writes, safe under
  WAL mode): `list_sessions`/`list_session_motors` populate the session/
  motor pickers, `compute_motor_statistics` returns min/max/avg current,
  frequency, temperature, and voltage plus fault-activation and
  command-outcome counts for one motor across one session (every field is
  `None`/empty if the motor recorded zero samples, surfaced as "N/A" by
  the GUI rather than a misleading zero), and `fetch_samples` returns a
  session/motor's recorded samples, downsampled to at most
  `DEFAULT_MAX_POINTS = 2000` rows (by taking every Nth row) so a
  long-duration recording never forces the GUI to render hundreds of
  thousands of points at once.
- `gui/history_viewer.py`'s `HistoryViewerTab` reopens a past recording
  session: pick a session and one of its recorded motors to see the
  aggregate statistics, historical PyQtGraph graphs, and a filterable data
  table, all independent of whether any controller is currently
  connected. `MainWindow` wires its "Refresh Session List" to also run
  automatically whenever a recording session stops, so a just-finished
  test appears without the engineer needing to remember to refresh.

## Excel Export (Phase 11)

- `reporting/excel_export.py`'s `export_session_to_workbook` builds one
  `.xlsx` workbook per recorded session via XlsxWriter: a "Summary" sheet
  (session metadata plus the same per-motor statistics as the History
  Viewer, from `reporting.statistics`), one "Samples" sheet per recorded
  motor with **every** recorded measurement sample (not downsampled —
  unlike the GUI's graphs/table, full fidelity is the entire point of
  exporting), and shared sheets for fault events, motor commands, and
  communication events. Excel's hard per-worksheet row limit
  (`EXCEL_MAX_ROWS = 1,048,576`) is handled by splitting a motor's samples
  across additional numbered sheets rather than silently truncating data,
  for sessions long/frequent enough to exceed it.
- `ExcelExportWorker` runs the export on a background `QThread`
  (`export_succeeded`/`export_failed` signals), so generating a report for
  a long recording never freezes the GUI. `gui/history_viewer.py`'s
  "Export to Excel..." button wires this up with a save-file dialog and a
  status label.

