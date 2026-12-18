"""Simulated ConveyLinx-ERSC-E Modbus TCP server for software testing.

**Simulation only.** This module exists so the communication layer and its
automated tests can run without a physical controller (project testing
requirement, spec section 17: "Implement a simulated controller mode for
software testing... Never send commands to actual hardware while
simulation mode is active."). It must never be pointed at, or confused
with, a real controller connection.

It only emulates enough of a ConveyLinx-ERSC-E in PLC I/O mode to exercise
this application's read-only Modbus communication layer: a Modbus TCP
server backed by an in-memory holding-register array that tests can
populate at specific offsets either before starting the server (to set
up initial conditions) or while it is running (to simulate a register
changing live, e.g. a fault activating on an already-connected
controller).
"""

from __future__ import annotations

import contextlib
import socket
import threading
import time

from pymodbus.constants import ExcCodes
from pymodbus.server import ServerStop, StartTcpServer
from pymodbus.simulator.simdata import DataType, SimData
from pymodbus.simulator.simdevice import SimDevice

# Comfortably covers the manual's documented 512 "physical" module
# registers plus the assembled input (4:1700+) and output (4:1800+) ranges.
REGISTER_COUNT = 4000


def _find_free_port(host: str) -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind((host, 0))
        return probe.getsockname()[1]


def _wait_for_port(host: str, port: int, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with contextlib.suppress(OSError):
            with socket.create_connection((host, port), timeout=0.2):
                return
        time.sleep(0.05)
    raise TimeoutError(f"Simulated controller did not start listening on {host}:{port}")


class SimulatedController:
    """Runs a local Modbus TCP server that mimics an ERSC in PLC I/O mode.

    Only the registers exercised by this application's communication layer
    are meaningfully populated; this is not a complete emulation of the
    controller's 512 module registers.

    **Why this uses pymodbus's SimDevice API directly, not the deprecated
    ModbusDeviceContext/ModbusSequentialDataBlock classes**: pymodbus 3.16
    builds its own internal copy of the register array exactly once, when
    the server starts (``SimDevice.build_device()``), fully decoupled from
    the ``SimData``/block objects used to construct it. Mutating those
    objects afterward (as a first version of this class did, via
    ``block.simdata[...].values``) has no effect on what a running server
    actually serves — ``action`` (below) is the only pymodbus-provided hook
    that receives a reference to the real, live, served register list.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        self.host = host
        self.port = port
        self._values = [0] * REGISTER_COUNT
        # Offsets set via set_register()/set_registers() after start(),
        # not yet applied to the running server's live register list.
        # Flushed into that list by _apply_pending_writes (see start()),
        # which runs on the server's own thread the next time it handles
        # any request, avoiding unsynchronized cross-thread list writes.
        self._pending_writes: dict[int, int] = {}
        self._thread: threading.Thread | None = None
        self._running = False

    def set_register(self, offset: int, value: int) -> None:
        """Set a raw holding register value at a 0-based pymodbus offset.

        Safe to call both before start() (to pre-populate registers) and
        after start() (to simulate a register changing live) — in the
        latter case, the change is visible to clients as soon as the
        server processes its next request (typically the next poll).
        """
        if not 0 <= offset < len(self._values):
            raise ValueError(f"offset {offset} out of range for simulated register array")
        value &= 0xFFFF
        self._values[offset] = value
        if self._running:
            self._pending_writes[offset] = value

    def set_registers(self, base_offset: int, values: list[int]) -> None:
        """Set a contiguous block of raw holding register values."""
        for i, value in enumerate(values):
            self.set_register(base_offset + i, value)

    async def _apply_pending_writes(
        self,
        _func_code: int,
        _start_address: int,
        _address: int,
        _count: int,
        registers: list[int],
        _set_values: list[int] | list[bool] | None,
    ) -> ExcCodes | None:
        """SimDevice ``action`` hook: flush pending set_register() calls.

        Runs on the server's own asyncio loop immediately before it
        processes any request against the holding-register block,
        applying (and clearing) every offset queued by set_register()
        since this last ran. Returning None means "continue normal
        request processing" (see SimDevice.action's docstring).
        """
        if self._pending_writes:
            pending, self._pending_writes = self._pending_writes, {}
            for offset, value in pending.items():
                if 0 <= offset < len(registers):
                    registers[offset] = value
        return None

    def start(self) -> None:
        """Start the simulated Modbus TCP server in a background thread."""
        if self.port == 0:
            self.port = _find_free_port(self.host)

        device = SimDevice(
            id=0,
            simdata=(
                [SimData(address=0, count=1, values=[False], datatype=DataType.BITS)],  # coils (unused)
                [SimData(address=0, count=1, values=[False], datatype=DataType.BITS)],  # discrete inputs (unused)
                [SimData(address=0, count=1, values=list(self._values), datatype=DataType.REGISTERS)],  # holding
                [SimData(address=0, count=1, values=0, datatype=DataType.REGISTERS)],  # input registers (unused)
            ),
            action=self._apply_pending_writes,
        )

        self._thread = threading.Thread(
            target=StartTcpServer,
            kwargs={"context": device, "address": (self.host, self.port)},
            daemon=True,
        )
        self._thread.start()
        _wait_for_port(self.host, self.port)
        self._running = True

    def stop(self) -> None:
        """Stop the simulated Modbus TCP server. Safe to call more than once."""
        if not self._running:
            return
        self._running = False
        self._pending_writes.clear()
        ServerStop()
        if self._thread:
            self._thread.join(timeout=2)
            self._thread = None

