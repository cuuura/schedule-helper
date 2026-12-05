"""Physical settings table used by each supported workspace format."""


def settings_table(connection):
    found = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_settings'"
    ).fetchone()
    return "workspace_settings" if found else "sample_settings"


TASK_NOTIFICATION_PREFIX = "notification_task:"


def write_setting(connection, key, value):
    table = settings_table(connection)
    if value is None:
        connection.execute(f"DELETE FROM {table} WHERE key=?", (key,))
    else:
        connection.execute(f"""INSERT INTO {table}(key,value) VALUES (?,?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE value IS NOT excluded.value""", (key, value))
