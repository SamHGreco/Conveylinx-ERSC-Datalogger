"""PySide6 desktop interface.

Modules:
    main_window: Top-level window, navigation between sections, and the
        always-accessible STOP control.
    dashboard: Live motor measurements and status overview.
    motor_control: Start/stop, direction, and speed control widgets.
    live_trends: PyQtGraph real-time graphs.
    live_table: Continuously updating measurement table.
    event_log: Faults, commands, and communication events.
    history_viewer: Historical session viewer and statistics.
    controller_settings: Controller IP/motor naming/polling configuration.
"""
