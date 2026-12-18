"""Polling, measurement conversion, and fault decoding.

Modules:
    polling_manager: Wraps communication.controller_manager.ControllerManager,
        converting its raw per-controller reads into engineering-unit
        snapshots via data_processor, isolated from the GUI thread (Phase 3).
    data_processor: Converts raw register values into engineering units
        (current, frequency, temperature, voltage) and decodes motor/
        ConveyStop status, using verified manufacturer scaling factors
        (Phase 3). True mechanical motor speed is not computed automatically
        — see data_processor.estimate_mechanical_frequency_hz_senergy.
    fault_decoder: Tracks fault activation/recovery transitions across
        snapshots for event logging and graph markers (Phase 9).
"""

