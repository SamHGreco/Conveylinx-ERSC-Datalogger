"""Modbus TCP communication layer for PulseRoller ConveyLinx-ERSC-E controllers.

Modules:
    modbus_client: Low-level, blocking Modbus TCP client wrapper (pymodbus),
        read-only until Phase 5. Meant to be driven from a background
        thread so it never blocks the GUI (see controller_manager).
    controller_manager: Manages the set of configured controllers, their
        connection lifecycle, and automatic reconnection, one background
        QThread per controller.
    register_map: Manufacturer-verified register addresses, bit/scaling
        definitions, and the PLC I/O operating mode, transcribed from the
        ConveyLinx-ERSC-E manual with page citations (Phase 2).
    simulated_controller: A local Modbus TCP server used only for automated
        testing, so this layer can be exercised without real hardware.
"""

