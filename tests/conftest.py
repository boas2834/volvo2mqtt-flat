"""Gemeinsame Test-Umgebung: src/ importierbar machen und Standard-Einstellungen laden.

config.Dynaconf sucht settings.json relativ zum Arbeitsverzeichnis. Beim Start aus dem
Repo-Wurzelverzeichnis fehlt sie, deshalb laden wir src/settings.json hier explizit.
"""
import os
import sys

SRC = os.path.join(os.path.dirname(__file__), "..", "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from config import settings  # noqa: E402

if settings.get("babelLocale") is None:
    settings.load_file(path=os.path.join(SRC, "settings.json"))

import pytz  # noqa: E402
import util  # noqa: E402

if util.TZ is None:
    util.TZ = pytz.timezone("Europe/Berlin")
