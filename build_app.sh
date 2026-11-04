#!/bin/bash
# ─────────────────────────────────────────────────────────────────
#  Rechnungsprogramm – macOS .app erstellen
#  Einmalig ausführen, danach liegt die App in dist/
# ─────────────────────────────────────────────────────────────────
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$DIR"

echo ""
echo "╔══════════════════════════════════════════════════════╗"
echo "║   Rechnungsprogramm – .app Bundle erstellen         ║"
echo "╚══════════════════════════════════════════════════════╝"
echo ""

# ── Python prüfen ─────────────────────────────────────────────────
if ! command -v python3 &>/dev/null; then
    echo "❌ Python 3 nicht gefunden."
    exit 1
fi
echo "✅ $(python3 --version)"

# ── Pakete installieren ───────────────────────────────────────────
echo ""
echo "📦 Installiere Abhängigkeiten..."
pip3 install --quiet customtkinter reportlab py2app

# ── Icon erstellen (falls keins vorhanden) ────────────────────────
if [ ! -f "icon.icns" ]; then
    echo ""
    echo "🎨 Erstelle App-Icon..."
    python3 - << 'PYEOF'
import struct, zlib, os

# Minimales PNG 512×512 (einfarbig blau mit "R") als Basis
# Wir nutzen einen einfachen Weg: sips konvertiert PNG → icns
import subprocess, tempfile

# Erzeuge ein einfaches Icon via Python (512x512 PNG)
try:
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new("RGBA", (512, 512), (37, 99, 235, 255))
    draw = ImageDraw.Draw(img)
    # Großes "R" in weiß
    try:
        fnt = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 320)
    except Exception:
        fnt = ImageFont.load_default()
    draw.text((110, 60), "R", fill=(255,255,255,255), font=fnt)
    tmp_png = "/tmp/rp_icon_512.png"
    img.save(tmp_png)
    print("  (Pillow verwendet)")
except ImportError:
    # Fallback: sips mit einem Systembild
    tmp_png = None
    print("  (kein Pillow – verwende Systemicon als Fallback)")

if tmp_png and os.path.exists(tmp_png):
    # iconutil braucht einen .iconset-Ordner
    iconset = "/tmp/Rechnungsprogramm.iconset"
    os.makedirs(iconset, exist_ok=True)
    sizes = [16,32,64,128,256,512]
    for s in sizes:
        subprocess.run(["sips","-z",str(s),str(s),tmp_png,
                        "--out",f"{iconset}/icon_{s}x{s}.png"],
                       capture_output=True)
        subprocess.run(["sips","-z",str(s*2),str(s*2),tmp_png,
                        "--out",f"{iconset}/icon_{s}x{s}@2x.png"],
                       capture_output=True)
    result = subprocess.run(
        ["iconutil","-c","icns",iconset,"-o","icon.icns"],
        capture_output=True)
    if result.returncode == 0:
        print("  ✅ icon.icns erstellt")
    else:
        print("  ⚠️  iconutil fehlgeschlagen – App wird ohne Icon gebaut")
else:
    # Ohne eigenes Icon – py2app verwendet Standard-Icon
    open("icon.icns","wb").close()
PYEOF
fi

# ── Alte Build-Artefakte löschen ─────────────────────────────────
echo ""
echo "🗑  Bereinige alte Builds..."
rm -rf build dist

# ── .app erstellen ────────────────────────────────────────────────
echo ""
echo "🔨 Erstelle .app Bundle (kann 1–3 Minuten dauern)..."
python3 setup_app.py py2app 2>&1 | grep -v "^$" | tail -20

# ── Ergebnis prüfen ───────────────────────────────────────────────
APP_PATH="dist/Rechnungsprogramm.app"
if [ -d "$APP_PATH" ]; then
    SIZE=$(du -sh "$APP_PATH" | cut -f1)
    echo ""
    echo "╔══════════════════════════════════════════════════════╗"
    echo "║  ✅ Fertig!                                          ║"
    echo "╚══════════════════════════════════════════════════════╝"
    echo ""
    echo "  App-Größe: $SIZE"
    echo "  Speicherort: $DIR/dist/Rechnungsprogramm.app"
    echo ""
    echo "  Nächste Schritte:"
    echo "  1. App in Programme-Ordner kopieren:"
    echo "     cp -r dist/Rechnungsprogramm.app /Applications/"
    echo ""
    echo "  2. Beim ersten Start: Rechtsklick → Öffnen"
    echo "     (einmalig, weil App nicht signiert ist)"
    echo ""
    echo "  3. Optional: App ins Dock ziehen"
    echo ""
    # App direkt öffnen anbieten
    read -p "  App jetzt starten? [j/N] " antwort
    if [[ "$antwort" =~ ^[jJ]$ ]]; then
        open "$APP_PATH"
    fi
else
    echo ""
    echo "❌ Build fehlgeschlagen. Ausgabe oben prüfen."
    echo ""
    echo "Häufige Ursachen:"
    echo "  - pip3 install py2app  nochmal ausführen"
    echo "  - Xcode Command Line Tools: xcode-select --install"
    exit 1
fi
