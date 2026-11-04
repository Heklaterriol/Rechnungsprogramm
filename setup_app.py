"""
py2app Setup-Skript – erstellt eine macOS .app aus rechnungsprogramm.py

Ausführen:
    pip3 install py2app
    python3 setup_app.py py2app
"""
from setuptools import setup

APP     = ["rechnungsprogramm.py"]
OPTIONS = {
    "argv_emulation": False,
    "iconfile":       "icon.icns",      # wird automatisch erstellt wenn vorhanden
    "plist": {
        "CFBundleName":               "Rechnungsprogramm",
        "CFBundleDisplayName":        "Rechnungsprogramm",
        "CFBundleIdentifier":         "ch.local.rechnungsprogramm",
        "CFBundleVersion":            "4.0.0",
        "CFBundleShortVersionString": "4.0",
        "NSHumanReadableCopyright":   "",
        "LSMinimumSystemVersion":     "12.0",
        # Kein Dock-Hide, kein Terminal-Fenster:
        "LSUIElement":                False,
        "NSHighResolutionCapable":    True,
    },
    "includes": ["html_pdf"],          # eigener Template-Renderer (html_pdf.py)
    "packages": [
        "customtkinter", "reportlab", "sqlite3",
    ],
    "excludes": [
        "weasyprint", "test", "unittest",
    ],
}

setup(
    name    = "Rechnungsprogramm",
    app     = APP,
    options = {"py2app": OPTIONS},
)
