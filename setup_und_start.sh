#!/bin/bash
# ─────────────────────────────────────────────────────────────
#  Rechnungsprogramm – Setup & Start (macOS / Apple Silicon)
# ─────────────────────────────────────────────────────────────
set -e

DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

echo ""
echo "╔══════════════════════════════════════════╗"
echo "║      Rechnungsprogramm – Setup           ║"
echo "╚══════════════════════════════════════════╝"
echo ""

# Python prüfen
if ! command -v python3 &>/dev/null; then
    echo "❌  Python 3 nicht gefunden."
    echo "    Bitte installiere Python von https://www.python.org/downloads/"
    exit 1
fi

PY=$(python3 --version)
echo "✅  $PY gefunden"

# pip sicherstellen
python3 -m ensurepip --upgrade 2>/dev/null || true

# Pakete installieren
echo ""
echo "📦  Installiere / prüfe benötigte Pakete …"

install_pkg() {
    PKG="$1"
    IMPORT="$2"
    if python3 -c "import $IMPORT" 2>/dev/null; then
        echo "    ✅  $PKG bereits installiert"
    else
        echo "    ⬇️   Installiere $PKG …"
        pip3 install --quiet "$PKG"
        echo "    ✅  $PKG installiert"
    fi
}

install_pkg "customtkinter"  "customtkinter"
install_pkg "reportlab"      "reportlab"

echo ""
echo "🚀  Starte Rechnungsprogramm …"
echo ""

python3 "$DIR/rechnungsprogramm.py"
