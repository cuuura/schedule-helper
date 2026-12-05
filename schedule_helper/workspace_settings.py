"""Physical settings table used by each supported workspace format."""


def settings_table(connection):
    found = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_settings'"
    ).fetchone()
    return "workspace_settings" if found else "sample_settings"
