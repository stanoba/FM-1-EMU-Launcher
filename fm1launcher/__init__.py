"""FM-1 EMU Launcher: pick a firmware, download it if needed, play it in fm1-emu's fm1-live."""

__version__ = "0.1.0"

APP_NAME = "FM-1 EMU Launcher"
PROJECT_URL = "https://github.com/stanoba/FM-1-EMU-Launcher"

# The Firmware Hub asks apps to read its catalog "with a User-Agent that says who you are".
USER_AGENT = f"FM-1-EMU-Launcher/{__version__} (+{PROJECT_URL})"
