import sys

from jarvis.paths import CONFIG_DIR, LEGACY_HOST_DIR


def install_legacy_host() -> None:
    legacy = str(LEGACY_HOST_DIR)
    if legacy not in sys.path:
        sys.path.insert(0, legacy)
    import config_loader

    base = str(CONFIG_DIR)
    config_loader.BASE_DIR = base
    config_loader.SETTINGS_FILE = str(CONFIG_DIR / "settings.json")
    config_loader.COMMANDS_FILE = str(CONFIG_DIR / "commands.json")