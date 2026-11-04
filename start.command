#!/bin/bash
# Doppelklick-Start für macOS Finder
# Einmalig ausführbar machen: chmod +x start.command
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"
python3 rechnungsprogramm.py
