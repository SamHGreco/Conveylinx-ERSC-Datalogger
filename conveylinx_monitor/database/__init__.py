"""SQLite persistence: schema, session lifecycle, and data access.

Modules:
    database_manager: Connection management, schema creation/migration,
        indexing, WAL mode, and batched inserts, kept off the GUI thread.
    session_manager: Recording session lifecycle (start/stop, selected
        controllers/motors, sampling interval, session metadata).
    models: Table/row definitions for controllers, motors, recording
        sessions, session motor selections, measurement samples, motor
        commands, motor status events, fault events, and communication
        events.
"""
