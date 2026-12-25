from miramedia.settings_base import SettingsSection


class DbConfig(SettingsSection):
    host: str = "localhost"
    port: int = 5432
    user: str = "miramedia"
    password: str = "miramedia"  # noqa: S105
    dbname: str = "miramedia"
