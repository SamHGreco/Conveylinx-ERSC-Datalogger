"""Low-level Modbus TCP client wrapper around pymodbus.

**Phase 2 added read-only access. Phase 4 adds single-register writes**,
used by the ``control`` package to issue motor commands. Writes always
target an individual, physically-addressable "module register" (e.g. a
``RegisterDefinition.module_address`` from :mod:`register_map`), never the
Output Assembly's virtual base address — see the register_map module
docstring: the "must start at the first assembly register" rule applies
only to the 4:1700+/4:1800+ virtual assembly ranges, not to individual
module registers, so a single-register write cannot clobber unrelated
registers that happen to share the same assembly block.

Whether a write is actually safe to issue against real hardware is a
decision for the ``control`` package (validation plus the
``hardware_commands_enabled`` gate — see
:class:`control.command_manager.CommandManager`), not this module — this
class will write to whatever it is connected to.

Instances of :class:`ModbusClient` perform blocking pymodbus calls and are
meant to be driven from a background thread (see
:class:`communication.controller_manager.ControllerManager`) so GUI code
never blocks on Modbus I/O.
"""

from __future__ import annotations

import logging

from pymodbus.client import ModbusTcpClient
from pymodbus.exceptions import ModbusException

from .register_map import Assembly

logger = logging.getLogger("conveylinx_monitor.communication.modbus_client")

DEFAULT_MODBUS_PORT = 502


class ModbusReadError(RuntimeError):
    """Raised when a Modbus holding-register read fails or errors."""


class ModbusWriteError(RuntimeError):
    """Raised when a Modbus holding-register write fails or errors."""


class ModbusClient:
    """Blocking Modbus TCP client for a single ConveyLinx-ERSC-E controller."""

    DEFAULT_PORT = DEFAULT_MODBUS_PORT

    def __init__(
        self,
        ip_address: str,
        port: int = DEFAULT_MODBUS_PORT,
        timeout: float = 3.0,
    ) -> None:
        self.ip_address = ip_address
        self.port = port
        self._client = ModbusTcpClient(ip_address, port=port, timeout=timeout)

    def connect(self) -> bool:
        """Open the TCP connection. Returns True on success."""
        return self._client.connect()

    def close(self) -> None:
        """Close the TCP connection."""
        self._client.close()

    @property
    def connected(self) -> bool:
        return self._client.connected

    def read_assembly(self, assembly: Assembly) -> list[int]:
        """Read an entire assembly, starting at its documented base address.

        Per the manufacturer documentation (register_map module docstring),
        assemblies must always be read starting at their first register;
        reading from any other offset within the assembly returns an error
        from the module.

        Raises:
            ModbusReadError: If the read fails at the transport level or the
                controller returns a Modbus exception response.
        """
        try:
            response = self._client.read_holding_registers(
                assembly.base_offset, count=assembly.length
            )
        except (ModbusException, OSError) as exc:
            # OSError covers abrupt socket-level failures (e.g. the peer closing
            # the TCP connection) that pymodbus does not wrap in ModbusException.
            raise ModbusReadError(
                f"Modbus read failed for {self.ip_address}:{self.port} "
                f"(assembly '{assembly.name}'): {exc}"
            ) from exc

        if response.isError():
            raise ModbusReadError(
                f"Controller {self.ip_address}:{self.port} returned a Modbus "
                f"error for assembly '{assembly.name}': {response}"
            )

        return list(response.registers)

    def read_register(self, address: int) -> int:
        """Read a single holding register at a 0-based pymodbus address.

        Mainly useful for diagnostics/tests that need to read back an
        individual module register rather than a whole assembly.
        """
        try:
            response = self._client.read_holding_registers(address, count=1)
        except (ModbusException, OSError) as exc:
            raise ModbusReadError(
                f"Modbus read failed for {self.ip_address}:{self.port} (register {address}): {exc}"
            ) from exc

        if response.isError():
            raise ModbusReadError(
                f"Controller {self.ip_address}:{self.port} returned a Modbus "
                f"error for register {address}: {response}"
            )

        return response.registers[0]

    def write_register(self, address: int, value: int) -> None:
        """Write a single holding register at a 0-based pymodbus address.

        Args:
            address: 0-based pymodbus address (see
                :func:`register_map.modbus_address_to_offset`).
            value: 16-bit unsigned register value to write.

        Raises:
            ModbusWriteError: If the write fails at the transport level or
                the controller returns a Modbus exception response.
        """
        try:
            response = self._client.write_register(address, value)
        except (ModbusException, OSError) as exc:
            raise ModbusWriteError(
                f"Modbus write failed for {self.ip_address}:{self.port} (register {address}): {exc}"
            ) from exc

        if response.isError():
            raise ModbusWriteError(
                f"Controller {self.ip_address}:{self.port} returned a Modbus "
                f"error writing register {address}: {response}"
            )

