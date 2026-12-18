"""Motor command issuance, validation, and safety interlocks.

Modules:
    motor_controller: Issues start/stop, direction, and speed commands by
        writing individual module registers, and tracks the application's
        commanded (not necessarily achieved) motor state (Phase 4).
    command_validator: Pure, I/O-free pre-transmission validation
        (connection state, motor availability/digital-mode, faults, speed
        limits, operating mode, duplicate/no-op suppression, and the
        stop-before-reversing rule) (Phase 4).
    command_manager: Sequencing, the simulation/hardware-enable safety gate,
        and command-result classification (blocked / accepted / achieved /
        failed / timed out) (Phase 4).

Register definitions and the controller operating mode (PLC I/O) were
verified against the manufacturer's manual in Phase 2. Writing to *real*
hardware still requires both the engineer-confirmed
``hardware_commands_enabled`` flag and controlled testing on a safely
isolated conveyor setup (spec section 17) — neither of which this phase
performs; Phase 4 is exercised only against the simulated controller.
"""

