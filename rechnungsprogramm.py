#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Rechnungsprogramm für macOS  –  v4
Benötigt: pip3 install customtkinter reportlab
Gehört dazu: html_pdf.py (muss im selben Ordner liegen)
"""

import customtkinter as ctk
import tkinter
import sqlite3, os, shutil, subprocess, json, re, tempfile, urllib.request
from datetime import date, datetime
from html import escape as _esc
from tkinter import messagebox, filedialog

try:
    from html_pdf import render_html_pdf, fill_template, unresolved_tags
except ImportError:     # html_pdf.py fehlt: App startet, meldet es bei der PDF-Erstellung
    render_html_pdf = fill_template = unresolved_tags = None

# ── Konfiguration ──────────────────────────────────────────────────────────────
# Datenpfad: ~/Library/Application Support/Rechnungsprogramm
# (funktioniert sowohl als .py als auch als .app)
_HOME        = os.path.expanduser("~")
APP_DIR      = os.path.join(_HOME, "Library", "Application Support",
                            "Rechnungsprogramm")
os.makedirs(APP_DIR, exist_ok=True)

DB_PATH     = os.path.join(APP_DIR, "daten.db")
TMPL_DIR    = os.path.join(APP_DIR, "templates")
BACKUP_DIR  = os.path.join(APP_DIR, "backups")
BACKUP_MAX  = 10
BACKUP_TAGE = 7

ctk.set_appearance_mode("System")
ctk.set_default_color_theme("blue")

# ── Farben für Outline-Buttons (hell/dunkel-kompatibel) ───────────────────────
BTN_OUTLINE = dict(
    fg_color        = "transparent",
    border_width    = 1,
    border_color    = ("gray50", "gray60"),
    text_color      = ("gray10", "gray90"),
    hover_color     = ("gray80", "gray30"),
)


# ══════════════════════════════════════════════════════════════════════════════
# Datenbank
# ══════════════════════════════════════════════════════════════════════════════
def db_connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn

def db_init():
    with db_connect() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS kunden (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT NOT NULL,
            firma       TEXT,
            adresse     TEXT,
            plz         TEXT,
            ort         TEXT,
            land        TEXT,
            email       TEXT,
            stundensatz REAL NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS posten (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            kunde_id     INTEGER NOT NULL REFERENCES kunden(id) ON DELETE CASCADE,
            datum        TEXT NOT NULL,
            beschreibung TEXT NOT NULL,
            typ          TEXT NOT NULL DEFAULT 'arbeit',
            dauer_min    INTEGER NOT NULL DEFAULT 0,
            betrag       REAL    NOT NULL DEFAULT 0,
            abgerechnet  INTEGER NOT NULL DEFAULT 0,
            rechnung_id  INTEGER REFERENCES rechnungen(id)
        );
        CREATE TABLE IF NOT EXISTS rechnungen (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            nummer          TEXT NOT NULL UNIQUE,
            kunde_id        INTEGER NOT NULL REFERENCES kunden(id),
            datum           TEXT NOT NULL,
            betrag_netto    REAL NOT NULL DEFAULT 0,
            mwst_prozent    REAL NOT NULL DEFAULT 0,
            pdf_pfad        TEXT,
            storniert       INTEGER NOT NULL DEFAULT 0,
            bezahlt         INTEGER NOT NULL DEFAULT 0,
            wechselkurs     REAL,
            wechsel_waehrung TEXT,
            template        TEXT,
            snapshot        TEXT,
            bemerkung       TEXT
        );
        CREATE TABLE IF NOT EXISTS einstellungen (
            schluessel TEXT PRIMARY KEY,
            wert       TEXT
        );
        """)
        # ── Migrationen ──────────────────────────────────────────────────────
        def spalten(tbl):
            return [r[1] for r in conn.execute(
                f"PRAGMA table_info({tbl})").fetchall()]

        # kunden.land
        if "land" not in spalten("kunden"):
            conn.execute("ALTER TABLE kunden ADD COLUMN land TEXT")

        # arbeiten → posten migrieren (alte Tabelle umbenennen)
        tbls = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
        if "arbeiten" in tbls and "posten" not in tbls:
            conn.executescript("""
            CREATE TABLE posten (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kunde_id INTEGER NOT NULL REFERENCES kunden(id) ON DELETE CASCADE,
                datum TEXT NOT NULL, beschreibung TEXT NOT NULL,
                typ TEXT NOT NULL DEFAULT 'arbeit',
                dauer_min INTEGER NOT NULL DEFAULT 0,
                betrag REAL NOT NULL DEFAULT 0,
                abgerechnet INTEGER NOT NULL DEFAULT 0,
                rechnung_id INTEGER REFERENCES rechnungen(id)
            );
            INSERT INTO posten (id,kunde_id,datum,beschreibung,typ,
                                dauer_min,abgerechnet,rechnung_id)
            SELECT id,kunde_id,datum,beschreibung,'arbeit',
                   dauer_min,abgerechnet,rechnung_id FROM arbeiten;
            """)

        # rechnungen: neue Spalten
        rcols = spalten("rechnungen")
        for col, defn in [
            ("storniert",        "INTEGER NOT NULL DEFAULT 0"),
            ("bezahlt",          "INTEGER NOT NULL DEFAULT 0"),
            ("wechselkurs",      "REAL"),
            ("wechsel_waehrung", "TEXT"),
            ("template",         "TEXT"),
            ("snapshot",         "TEXT"),
            ("bemerkung",        "TEXT"),
        ]:
            if col not in rcols:
                conn.execute(
                    f"ALTER TABLE rechnungen ADD COLUMN {col} {defn}")

        # posten.betrag / posten.typ falls aus alter Migration fehlend
        pcols = spalten("posten")
        if "betrag" not in pcols:
            conn.execute("ALTER TABLE posten ADD COLUMN betrag REAL NOT NULL DEFAULT 0")
        if "typ" not in pcols:
            conn.execute("ALTER TABLE posten ADD COLUMN typ TEXT NOT NULL DEFAULT 'arbeit'")


# ══════════════════════════════════════════════════════════════════════════════
# Hilfsfunktionen
# ══════════════════════════════════════════════════════════════════════════════
def min_zu_hms(minuten):
    h, m = int(minuten) // 60, int(minuten) % 60
    return f"{h}h {m:02d}min"

def min_zu_h(minuten):
    return minuten / 60.0

def naechste_rechnungsnummer():
    with db_connect() as conn:
        row = conn.execute(
            "SELECT nummer FROM rechnungen ORDER BY id DESC LIMIT 1"
        ).fetchone()
    if not row:
        return f"RE-{date.today().year}-0001"
    m = re.search(r"(\d+)$", row["nummer"])
    n = (int(m.group(1)) + 1) if m else 1
    return f"RE-{date.today().year}-{n:04d}"

def zentriere_fenster(fenster, breite, hoehe):
    fenster.update_idletasks()
    sw, sh = fenster.winfo_screenwidth(), fenster.winfo_screenheight()
    fenster.geometry(f"{breite}x{hoehe}+{(sw-breite)//2}+{(sh-hoehe)//2}")

def hole_einstellung(key, standard=""):
    with db_connect() as conn:
        r = conn.execute(
            "SELECT wert FROM einstellungen WHERE schluessel=?", (key,)
        ).fetchone()
    return r["wert"] if r else standard

def setze_einstellung(key, wert):
    with db_connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO einstellungen (schluessel,wert) VALUES (?,?)",
            (key, wert)
        )

def hole_waehrung():
    return hole_einstellung("waehrung", "EUR")

def hole_wechselkurs(von_waehrung, zu_waehrung):
    """
    Tageskurs von_waehrung → zu_waehrung.
    Reihenfolge:
      1. Manuelle CSV-Datei (wechselkurse.csv im App-Verzeichnis)
      2. EZB-Tageskurs-XML
      3. frankfurter.app JSON-API
      4. open.er-api.com JSON-API
    Gibt float oder None zurück. Schreibt Fehler in wechselkurs_log.txt.
    """
    if von_waehrung == zu_waehrung:
        return 1.0

    von = von_waehrung.upper()
    zu  = zu_waehrung.upper()
    log_pfad = os.path.join(APP_DIR, "wechselkurs_log.txt")

    def _log(msg):
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            with open(log_pfad, "a", encoding="utf-8") as f:
                f.write(f"[{ts}] {msg}\n")
        except Exception:
            pass

    def _fetch(url):
        """HTTP-GET mit SSL-Fallback für macOS ohne Zertifikate."""
        import ssl
        headers = {"User-Agent": "RechnungsProgramm/3"}
        # Erst mit normaler SSL-Prüfung versuchen
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=8) as r:
                return r.read()
        except Exception as e1:
            if "CERTIFICATE" in str(e1).upper() or "SSL" in str(e1).upper():
                # SSL-Fehler → ohne Zertifikatsprüfung wiederholen
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                try:
                    req = urllib.request.Request(url, headers=headers)
                    with urllib.request.urlopen(req, timeout=8,
                                               cafile=None,
                                               context=ctx) as r:
                        _log(f"SSL-Bypass verwendet für {url}")
                        return r.read()
                except Exception as e2:
                    raise e2
            raise e1

    # ── 1. Manuelle CSV  (wechselkurse.csv) ──────────────────────────────────
    csv_pfad = os.path.join(APP_DIR, "wechselkurse.csv")
    if os.path.exists(csv_pfad):
        try:
            bester_kurs, bestes_datum = None, ""
            with open(csv_pfad, encoding="utf-8") as f:
                for zeile in f:
                    zeile = zeile.strip()
                    if not zeile or zeile.startswith("#"):
                        continue
                    teile = [t.strip() for t in zeile.split(",")]
                    if len(teile) < 4:
                        continue
                    d, v, z, k = (teile[0], teile[1].upper(),
                                  teile[2].upper(), teile[3])
                    if v == von and z == zu and d >= bestes_datum:
                        bestes_datum = d
                        bester_kurs  = float(k)
            if bester_kurs is not None:
                _log(f"CSV: 1 {von} = {bester_kurs} {zu} (Datum: {bestes_datum})")
                return bester_kurs
        except Exception as e:
            _log(f"CSV-Fehler: {e}")

    # ── 2. EZB-XML ────────────────────────────────────────────────────────────
    if von == "EUR":
        try:
            url  = ("https://www.ecb.europa.eu/stats/eurofxref/"
                    "eurofxref-daily.xml")
            inhalt = _fetch(url).decode("utf-8")
            m = re.search(
                r'currency=["\']' + re.escape(zu)
                + r'["\'][^/]*rate=["\']([0-9.]+)["\']', inhalt)
            if not m:
                m = re.search(
                    r'rate=["\']([0-9.]+)["\'][^/]*currency=["\']'
                    + re.escape(zu) + r'["\']', inhalt)
            if m:
                kurs = float(m.group(1))
                _log(f"EZB-XML: 1 EUR = {kurs} {zu}")
                return kurs
            _log(f"EZB-XML: {zu} nicht gefunden")
        except Exception as e:
            _log(f"EZB-XML-Fehler: {e}")

    # ── 3. frankfurter.app ────────────────────────────────────────────────────
    try:
        url  = f"https://api.frankfurter.app/latest?from={von}&to={zu}"
        data = json.loads(_fetch(url))
        kurs = data.get("rates", {}).get(zu)
        if kurs:
            _log(f"frankfurter.app: 1 {von} = {kurs} {zu}")
            return float(kurs)
        _log(f"frankfurter.app: {zu} nicht in Antwort")
    except Exception as e:
        _log(f"frankfurter.app-Fehler: {e}")

    # ── 4. open.er-api.com ────────────────────────────────────────────────────
    try:
        url  = f"https://open.er-api.com/v6/latest/{von}"
        data = json.loads(_fetch(url))
        kurs = data.get("rates", {}).get(zu)
        if kurs:
            _log(f"open.er-api.com: 1 {von} = {kurs} {zu}")
            return float(kurs)
        _log(f"open.er-api.com: {zu} nicht in Antwort")
    except Exception as e:
        _log(f"open.er-api.com-Fehler: {e}")

    _log(f"ALLE Quellen fehlgeschlagen für {von}→{zu}")
    return None


# ══════════════════════════════════════════════════════════════════════════════
# Backup-System
# ══════════════════════════════════════════════════════════════════════════════
def backup_dateiname():
    ts = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    return os.path.join(BACKUP_DIR, f"daten_backup_{ts}.db")

def backup_erstellen(still=False):
    if not os.path.exists(DB_PATH):
        return None
    os.makedirs(BACKUP_DIR, exist_ok=True)
    ziel = backup_dateiname()
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(ziel)
    src.backup(dst); dst.close(); src.close()
    _backup_aufraumen()
    if not still:
        messagebox.showinfo("Backup erstellt",
            f"Backup gespeichert:\n{os.path.basename(ziel)}")
    return ziel

def backup_einspielen(pfad):
    if not os.path.exists(pfad):
        messagebox.showerror("Fehler", f"Datei nicht gefunden:\n{pfad}")
        return False
    if os.path.exists(DB_PATH):
        backup_erstellen(still=True)
    src = sqlite3.connect(pfad)
    dst = sqlite3.connect(DB_PATH)
    src.backup(dst); dst.close(); src.close()
    return True

def backup_liste():
    if not os.path.exists(BACKUP_DIR):
        return []
    d = [f for f in os.listdir(BACKUP_DIR)
         if f.startswith("daten_backup_") and f.endswith(".db")]
    d.sort(reverse=True)
    return d

def _backup_aufraumen():
    for alt in backup_liste()[BACKUP_MAX:]:
        try: os.remove(os.path.join(BACKUP_DIR, alt))
        except OSError: pass

def backup_letztes_datum():
    alle = backup_liste()
    if not alle: return None
    m = re.search(r"(\d{4}-\d{2}-\d{2})", alle[0])
    if m:
        try: return datetime.strptime(m.group(1), "%Y-%m-%d").date()
        except: pass
    return None

def backup_faellig():
    letztes = backup_letztes_datum()
    return letztes is None or (date.today() - letztes).days >= BACKUP_TAGE


# ══════════════════════════════════════════════════════════════════════════════
# Templates
# ══════════════════════════════════════════════════════════════════════════════
def template_liste():
    """Liste aller .html-Dateien im templates-Ordner, Standard zuerst."""
    os.makedirs(TMPL_DIR, exist_ok=True)
    dateien = [f for f in os.listdir(TMPL_DIR) if f.lower().endswith(".html")]
    dateien.sort(key=lambda f: (0 if f == "standard.html" else 1, f.lower()))
    return dateien

def template_pfad(name):
    return os.path.join(TMPL_DIR, name)

def template_default():
    alle = template_liste()
    if alle: return alle[0]
    _erstelle_standard_template()
    return "standard.html"

# Mitgeliefertes Standard-Layout: für neue Installationen, für
# "Standard wiederherstellen" und als Notfall-Layout, falls ein eigenes
# Template einen Fehler enthält.
STANDARD_TEMPLATE = """\
<!DOCTYPE html>
<html lang="de">
<head>
<meta charset="UTF-8">
<title>Rechnung {{rechnung_nummer}}</title>
<!--
  RECHNUNGS-TEMPLATE
  ==================
  Platzhalter stehen in doppelten geschweiften Klammern (die komplette Liste
  steht unter Einstellungen > Templates). Teile, die nur bei Bedarf erscheinen,
  werden mit  #hat_auslagen, #hat_leistungen, #hat_bemerkung  bzw.  #storniert  als Block
  markiert (siehe unten).

  Tipps zum Anpassen:
  - Farben, Schriftgroessen, Abstaende: im style-Block unten aendern.
  - Logo: PNG/JPG in den Template-Ordner legen und z.B.
    <img src="logo.png" width="4cm" style="float:right"> einfuegen.
  - Seitenraender: @page { margin: oben rechts unten links; }
  - Das footer-Element steht auf jeder Seite ganz unten.
  - Der QR-Code (GiroCode zum Bezahlen per Banking-App) erscheint nur bei Euro-Rechnungen
    mit gueltiger IBAN in den Einstellungen.
  - Nicht unterstuetzt: Flexbox/Grid, Webfonts, Positionierung (siehe LIES_MICH.md).
  Mit "Vorschau" in den Einstellungen siehst du das Ergebnis sofort.
-->
<style>
  @page { size: A4; margin: 1.8cm 2cm 2.4cm 2cm; }
  body { font-family: Helvetica, Arial, sans-serif; font-size: 9.5pt; color: #222222; line-height: 1.35; }

  .banner { border: 1.5pt solid #cc0000; background: #fff0f0; color: #cc0000; text-align: center;
            font-size: 16pt; font-weight: bold; padding: 6pt; margin-bottom: 12pt; }
  .absender { font-size: 7.5pt; color: #777777; border-bottom: 0.5pt solid #bbbbbb;
              padding-bottom: 3pt; margin-bottom: 14pt; }
  table.kopf td { padding: 0; line-height: 1.5; }
  td.meta { text-align: right; }

  h1 { font-size: 17pt; border-bottom: 1.5pt solid #333333; padding-bottom: 4pt; margin: 24pt 0 10pt 0; }
  h2 { font-size: 10.5pt; color: #444444; margin: 14pt 0 4pt 0; }

  table.pos { width: 100%; margin: 2pt 0 8pt 0; }
  table.pos th { background: #f0f0f0; border-bottom: 0.5pt solid #aaaaaa; padding: 4pt 6pt;
                 font-size: 8.5pt; text-align: left; }
  table.pos td { border-bottom: 0.5pt solid #e2e2e2; padding: 4pt 6pt; font-size: 8.5pt; }

  table.summen { margin: 6pt 0 0 0; }
  table.summen td { padding: 2.5pt 0 2.5pt 22pt; }
  tr.gesamt td { font-weight: bold; font-size: 11pt; border-top: 0.8pt solid #333333;
                 border-bottom: 0.8pt solid #333333; padding-top: 4pt; padding-bottom: 4pt; }

  .bemerkung { margin-top: 16pt; }
  .zahlung { margin-top: 22pt; }
  table.zahltab td { padding: 0; }
  .qrtext { font-size: 7pt; color: #777777; }
  footer { font-size: 7.5pt; color: #777777; border-top: 0.5pt solid #cccccc; padding-top: 5pt; }
</style>
</head>
<body>

{{#storniert}}<div class="banner">STORNIERT</div>{{/storniert}}

<div class="absender">{{absender_name}} · {{absender_firma}} · {{absender_adresse}}, {{absender_plz}} {{absender_ort}} · {{absender_land}}</div>

<table class="kopf" width="100%">
  <tr>
    <td width="58%">
      <strong>{{kunde_firma}}</strong><br>
      {{kunde_name}}<br>
      {{kunde_adresse}}<br>
      {{kunde_plz}} {{kunde_ort}}<br>
      {{kunde_land}}
    </td>
    <td class="meta" width="42%">
      <strong>Rechnungsnummer:</strong> {{rechnung_nummer}}<br>
      <strong>Datum:</strong> {{rechnung_datum}}<br>
      <strong>Stundensatz:</strong> {{kunde_stundensatz}}&nbsp;{{waehrung}}/h
    </td>
  </tr>
</table>

<h1>Rechnung {{rechnung_nummer}}</h1>

<p>Sehr geehrte Damen und Herren,<br>
ich erlaube mir, folgende Leistungen in Rechnung zu stellen:</p>

{{#hat_leistungen}}
<h2>Erbrachte Leistungen</h2>
<table class="pos">
  <thead>
    <tr>
      <th>Datum</th>
      <th>Beschreibung</th>
      <th style="text-align:right">Dauer</th>
      <th style="text-align:right">Satz</th>
      <th style="text-align:right">Betrag</th>
    </tr>
  </thead>
  <tbody>
    {{leistungen}}
  </tbody>
</table>
{{/hat_leistungen}}

{{#hat_auslagen}}
<h2>Auslagen</h2>
<table class="pos">
  <thead>
    <tr>
      <th>Datum</th>
      <th>Beschreibung</th>
      <th style="text-align:right">Betrag</th>
    </tr>
  </thead>
  <tbody>
    {{auslagen}}
  </tbody>
</table>
{{/hat_auslagen}}

<table class="summen" align="right">
  {{#hat_leistungen}}
  <tr><td>Gesamtzeit:</td><td style="text-align:right"><strong>{{gesamt_stunden}}</strong></td></tr>
  <tr><td>Leistungen netto:</td><td style="text-align:right">{{leistungen_netto}}&nbsp;{{waehrung}}</td></tr>
  {{/hat_leistungen}}
  {{#hat_auslagen}}<tr><td>Auslagen:</td><td style="text-align:right">{{auslagen_summe}}&nbsp;{{waehrung}}</td></tr>{{/hat_auslagen}}
  <tr><td>Nettobetrag:</td><td style="text-align:right">{{gesamt_netto}}&nbsp;{{waehrung}}</td></tr>
  <tr><td>MwSt. {{mwst_prozent}}&nbsp;%:</td><td style="text-align:right">{{mwst_betrag}}&nbsp;{{waehrung}}</td></tr>
  <tr class="gesamt"><td>Gesamtbetrag:</td><td style="text-align:right">{{gesamt_brutto}}&nbsp;{{waehrung}}</td></tr>
</table>

{{#hat_bemerkung}}
<p class="bemerkung">{{bemerkung}}</p>
{{/hat_bemerkung}}

<div class="zahlung">
<table class="zahltab" width="100%">
  <tr>
    <td>
      <p>Bitte überweisen Sie den Betrag von <strong>{{gesamt_brutto}}&nbsp;{{waehrung}}</strong>
      innerhalb von 14 Tagen auf folgendes Konto:</p>
      <p>IBAN: {{absender_iban}}<br>
      BIC: {{absender_bic}}<br>
      Verwendungszweck: {{rechnung_nummer}}</p>
    </td>
    {{#hat_qr}}
    <td width="3.6cm" style="text-align:center">
      {{qr_code}}
      <span class="qrtext">Mit der Banking-App scannen</span>
    </td>
    {{/hat_qr}}
  </tr>
</table>
</div>

<p>Mit freundlichen Grüßen,<br>
<strong>{{absender_name}}</strong></p>

<footer>
  {{absender_name}} · {{absender_firma}} · {{absender_adresse}}, {{absender_plz}} {{absender_ort}}, {{absender_land}}<br>
  E-Mail: {{absender_email}} · Steuernr.: {{absender_steuernr}}
</footer>

</body>
</html>
"""

def _erstelle_standard_template(sichern=False):
    """standard.html neu schreiben.  sichern=True legt vorher eine Kopie
    (standard_vorher_<Zeitstempel>.bak) im Template-Ordner an."""
    os.makedirs(TMPL_DIR, exist_ok=True)
    pfad = os.path.join(TMPL_DIR, "standard.html")
    if sichern and os.path.exists(pfad):
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        shutil.copy(pfad, os.path.join(TMPL_DIR, f"standard_vorher_{ts}.bak"))
    with open(pfad, "w", encoding="utf-8") as f:
        f.write(STANDARD_TEMPLATE)


# ══════════════════════════════════════════════════════════════════════════════
# Tabellen-Widget  –  Spalten per Maus in der Breite verschiebbar
# ══════════════════════════════════════════════════════════════════════════════
class TabelleWidget(ctk.CTkScrollableFrame):
    """Liste mit verschiebbaren Spaltenrändern (wie in Excel): In der Titelzeile den
    Rand zwischen zwei Spalten mit der Maus ziehen.  Doppelklick auf den Rand setzt
    die Standardbreiten zurück.  Die Breiten werden je Liste gespeichert und wachsen
    bzw. schrumpfen mit dem Fenster mit."""
    MIN_W   = 44      # kleinste Spaltenbreite (px)
    AKT_W   = 98      # Breite einer Aktions-Spalte (Button 86 px + Rand 8 px + Reserve)
    GRIFF_W = 8       # Breite der Greifzone am Spaltenrand (px)
    _cursor_name = None

    def __init__(self, parent, cols, headers,
                 on_doppelklick=None, aktionen=None, name=None, gewichte=None):
        super().__init__(parent)
        self.cols           = cols
        self.headers        = headers
        self.on_doppelklick = on_doppelklick
        self.aktionen       = aktionen or []
        self.name           = name
        self._n_cols        = len(headers)
        self._n_akt         = len(self.aktionen)
        self._sp            = self._n_cols          # Füller-Spalte (nimmt freien Platz auf)
        self._a0            = self._n_cols + 1      # erste Aktions-Spalte
        self._zeilen_count  = 0
        self._letzte_breite = 0
        self._breiten             = None                  # Breiten in px (nach dem ersten Layout)
        self._drag          = None
        # Standardbreiten: Verhältnis der Spalten zueinander (z. B. Beschreibung breiter)
        g = (list(gewichte) if gewichte and len(gewichte) == self._n_cols
             else [1.0] * self._n_cols)
        self._std = [x / sum(g) for x in g]
        # aktuelle Breiten als Anteil der verfügbaren Breite (Summe <= 1)
        self._frac = self._lade_anteile() or list(self._std)

        for i in range(self._n_cols):
            self.columnconfigure(i, weight=0, minsize=self.MIN_W)
        self.columnconfigure(self._sp, weight=1, minsize=0)
        for j in range(self._n_akt):
            self.columnconfigure(self._a0 + j, weight=0, minsize=self.AKT_W)
        self._header_row()
        self.bind("<Configure>", self._on_configure, add="+")

    # ── Hilfen ────────────────────────────────────────────────────────────────
    def _pad(self, col):
        """1 px Abstand links der ersten und rechts der letzten Spalte."""
        letzte = self._a0 + self._n_akt - 1 if self._n_akt else self._sp
        return (1 if col == 0 else 0, 1 if col == letzte else 0)

    @staticmethod
    def _zelle_fixieren(lbl):
        """Zelle darf die Spalte nicht verbreitern (langer Text wird abgeschnitten)."""
        lbl.grid_propagate(False)
        return lbl

    def _verfuegbar(self):
        """Breite (px) für Datenspalten + Füller.  Ein paar Pixel Reserve verhindern,
        dass Rundung die Zeile breiter als die Liste macht (Tk quetscht sonst Buttons)."""
        return max(self._letzte_breite - self._n_akt * self.AKT_W - 6,
                   self._n_cols * self.MIN_W)

    def _cursor(self):
        if TabelleWidget._cursor_name is None:
            TabelleWidget._cursor_name = ""
            for n in ("resizeleftright", "sb_h_double_arrow", "size_we"):
                try:
                    tkinter.Frame(self, cursor=n).destroy()
                    TabelleWidget._cursor_name = n
                    break
                except tkinter.TclError:
                    continue
        return TabelleWidget._cursor_name

    # ── Speichern / Laden der Breiten ─────────────────────────────────────────
    def _key(self):
        return f"spalten_{self.name}_{self._n_cols}" if self.name else None

    def _lade_anteile(self):
        k = self._key()
        if not k:
            return None
        try:
            v = json.loads(hole_einstellung(k, "") or "null")
        except Exception:
            return None
        if (isinstance(v, list) and len(v) == self._n_cols
                and all(isinstance(x, (int, float)) and x > 0 for x in v)):
            total = sum(v)
            return [x / total for x in v] if total > 1.0 else list(v)
        return None

    def _speichere_anteile(self):
        k = self._key()
        if k:
            setze_einstellung(k, json.dumps([round(f, 4) for f in self._frac]))

    # ── Layout ────────────────────────────────────────────────────────────────
    def _on_configure(self, event):
        if event.widget is not self:
            return
        if self._breiten is not None and abs(event.width - self._letzte_breite) < 1:
            return
        self._letzte_breite = event.width
        self._anwenden()

    def _anwenden(self):
        """Breiten aus den Anteilen berechnen.  Schmale Spalten behalten ihre
        Mindestbreite; den Mehrbedarf tragen die breiteren Spalten, damit die
        Summe nie über den Rand der Liste hinausgeht."""
        avail = self._verfuegbar()
        w = [f * avail for f in self._frac]
        for _ in range(len(w) + 1):
            klein = [i for i, x in enumerate(w) if x < self.MIN_W]
            if not klein:
                break
            mehr = sum(self.MIN_W - w[i] for i in klein)
            for i in klein:
                w[i] = float(self.MIN_W)
            gross = [i for i, x in enumerate(w) if x > self.MIN_W]
            rest = sum(w[i] - self.MIN_W for i in gross)
            if rest <= 0:
                break
            faktor = max(0.0, 1.0 - mehr / rest)
            for i in gross:
                w[i] = self.MIN_W + (w[i] - self.MIN_W) * faktor
        self._breiten = w
        self._setze_spalten()

    def _setze_spalten(self):
        for i, w in enumerate(self._breiten):
            self.columnconfigure(i, minsize=int(round(w)))

    # ── Spaltenränder ziehen ──────────────────────────────────────────────────
    def _griff(self, lbl, i):
        g = tkinter.Frame(lbl, width=self.GRIFF_W, bd=0, highlightthickness=0,
                          bg=self._griff_farbe(False), cursor=self._cursor())
        g.place(relx=1.0, rely=0.0, relheight=1.0, anchor="ne")
        g.lift()
        g.bind("<Enter>", lambda e, g=g: g.configure(bg=self._griff_farbe(True)))
        g.bind("<Leave>", lambda e, g=g: g.configure(bg=self._griff_farbe(False)))
        g.bind("<ButtonPress-1>", lambda e, i=i: self._drag_start(e, i))
        g.bind("<B1-Motion>", self._drag_move)
        g.bind("<ButtonRelease-1>", self._drag_end)
        g.bind("<Double-Button-1>", lambda e: self._standardbreiten())

    @staticmethod
    def _griff_farbe(aktiv):
        hell = ctk.get_appearance_mode() == "Light"
        if aktiv:
            return "gray60" if hell else "gray50"
        return "gray80" if hell else "gray25"        # wie die Titelzeile (unsichtbar)

    def _verschiebe(self, start, i, dx):
        """Rand rechts von Spalte i um dx verschieben.  Zusätzliche Breite kommt zuerst
        aus freiem Platz, dann von den Spalten rechts davon; es geht nie über den
        Rand der Liste hinaus."""
        w = list(start)
        avail = self._verfuegbar()
        delta = max(self.MIN_W, start[i] + dx) - start[i]
        if delta > 0:
            noetig = delta - max(avail - sum(start), 0.0)
            j = i + 1
            while noetig > 0.01 and j < self._n_cols:
                nimm = min(max(w[j] - self.MIN_W, 0.0), noetig)
                w[j] -= nimm
                noetig -= nimm
                j += 1
            delta -= max(noetig, 0.0)
        w[i] = start[i] + delta
        return w

    def _drag_start(self, e, i):
        if self._breiten is not None:
            self._drag = {"i": i, "x0": e.x_root, "w0": list(self._breiten)}
        return "break"

    def _drag_move(self, e):
        d = self._drag
        if d:
            self._breiten = self._verschiebe(d["w0"], d["i"], e.x_root - d["x0"])
            avail = self._verfuegbar()
            self._frac = [w / avail for w in self._breiten]
            self._setze_spalten()
        return "break"

    def _drag_end(self, e):
        if self._drag:
            self._drag = None
            self._speichere_anteile()
        return "break"

    def _standardbreiten(self):
        self._drag = None
        self._frac = list(self._std)
        k = self._key()
        if k:
            setze_einstellung(k, "")
        self._anwenden()

    # ── Inhalt ────────────────────────────────────────────────────────────────
    def _header_row(self):
        bg = ("gray80", "gray25")
        for i, h in enumerate(self.headers):
            lbl = self._zelle_fixieren(ctk.CTkLabel(
                self, text=h, font=ctk.CTkFont(weight="bold"),
                fg_color=bg, corner_radius=0, anchor="w"))
            lbl.grid(row=0, column=i, sticky="nsew", padx=self._pad(i),
                     pady=(0, 2), ipadx=8, ipady=5)
            self._griff(lbl, i)
        # Füller + Platzhalter über den Aktions-Spalten (Titelzeile durchgehend)
        for col in [self._sp] + [self._a0 + j for j in range(self._n_akt)]:
            self._zelle_fixieren(ctk.CTkLabel(
                self, text="", fg_color=bg, corner_radius=0)).grid(
                row=0, column=col, sticky="nsew", padx=self._pad(col), pady=(0, 2))

    def setze_daten(self, daten):
        # Alte Zeilen entfernen (Zeile 0 = Titelzeile, bleibt)
        for widget in self.winfo_children():
            info = widget.grid_info()
            if info and int(info.get("row", 0)) > 0:
                widget.destroy()
        self._zeilen_count = 0
        for row in daten:
            self._zeile(row)

    def _zeile(self, row_data):
        rid   = row_data[0]
        werte = row_data[1:]
        r     = self._zeilen_count + 1   # Zeile 0 = Titelzeile
        self._zeilen_count += 1
        bg = ("gray95", "gray18")

        zellen = []
        for i, val in enumerate(werte[:self._n_cols]):
            lbl = self._zelle_fixieren(ctk.CTkLabel(
                self, text=str(val), anchor="w", fg_color=bg, corner_radius=0))
            lbl.grid(row=r, column=i, sticky="nsew", padx=self._pad(i),
                     pady=1, ipadx=8, ipady=5)
            zellen.append(lbl)
        # Füller: Zeilenbalken läuft bis zu den Buttons durch
        fueller = self._zelle_fixieren(ctk.CTkLabel(
            self, text="", fg_color=bg, corner_radius=0))
        fueller.grid(row=r, column=self._sp, sticky="nsew",
                     padx=self._pad(self._sp), pady=1)
        zellen.append(fueller)
        if self.on_doppelklick:
            for lbl in zellen:
                lbl.bind("<Double-Button-1>",
                         lambda e, rid=rid: self.on_doppelklick(rid))

        for j, (label, fn) in enumerate(self.aktionen):
            ctk.CTkButton(self, text=label, width=86, height=26,
                          **BTN_OUTLINE,
                          command=lambda rid=rid, fn=fn: fn(rid)
                          ).grid(row=r, column=self._a0 + j,
                                 padx=(2, 6), pady=4, sticky="e")


# ══════════════════════════════════════════════════════════════════════════════
# Haupt-App
# ══════════════════════════════════════════════════════════════════════════════
class App(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("Rechnungsprogramm")
        zentriere_fenster(self, 1150, 740)
        self.minsize(950, 620)
        db_init()
        if not template_liste():
            _erstelle_standard_template()
        self._build_ui()
        self.after(800, self._auto_backup)

    def _auto_backup(self):
        if backup_faellig():
            backup_erstellen(still=True)
            try: self.pages["einstellungen"].aktualisiere_backup_info()
            except Exception: pass

    def _build_ui(self):
        self.sidebar = ctk.CTkFrame(self, width=185, corner_radius=0)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        ctk.CTkLabel(self.sidebar, text="Rechnungs-\nprogramm",
                     font=ctk.CTkFont(size=16, weight="bold"),
                     justify="center").pack(pady=(24, 20), padx=12)
        self.nav_buttons = {}
        nav = [
            ("kunden",       "👤  Kunden"),
            ("posten",       "🕐  Posten"),
            ("uebersicht",   "📊  Übersicht"),
            ("rechnungen",   "🧾  Rechnungen"),
            ("auswertung",   "📋  Auswertung"),
            ("einstellungen","⚙️  Einstellungen"),
        ]
        for key, label in nav:
            btn = ctk.CTkButton(
                self.sidebar, text=label, anchor="w",
                fg_color="transparent", text_color=("gray10","gray90"),
                hover_color=("gray80","gray30"),
                command=lambda k=key: self._show_page(k))
            btn.pack(fill="x", padx=12, pady=3)
            self.nav_buttons[key] = btn

        self.content = ctk.CTkFrame(self, corner_radius=0,
                                    fg_color=("gray95","gray15"))
        self.content.pack(side="right", fill="both", expand=True)
        self.pages = {
            "kunden":        KundenSeite(self.content, self),
            "posten":        PostenSeite(self.content, self),
            "uebersicht":    UebersichtSeite(self.content, self),
            "rechnungen":    RechnungsListeSeite(self.content, self),
            "auswertung":    AuswertungsSeite(self.content, self),
            "einstellungen": EinstellungsSeite(self.content, self),
        }
        self._show_page("uebersicht")

    def _show_page(self, key):
        for p in self.pages.values():
            p.pack_forget()
        self.pages[key].pack(fill="both", expand=True)
        self.pages[key].aktualisieren()
        for k, btn in self.nav_buttons.items():
            btn.configure(
                fg_color=("gray75","gray35") if k==key else "transparent")

    def aktualisiere_alle(self):
        for p in self.pages.values():
            try: p.aktualisieren()
            except Exception: pass


# ══════════════════════════════════════════════════════════════════════════════
# Kunden-Seite
# ══════════════════════════════════════════════════════════════════════════════
class KundenSeite(ctk.CTkFrame):
    FELDER = [
        ("Name *",            "name",        "text"),
        ("Firma",             "firma",       "text"),
        ("Adresse",           "adresse",     "text"),
        ("PLZ",               "plz",         "text"),
        ("Ort",               "ort",         "text"),
        ("Land",              "land",        "text"),
        ("E-Mail",            "email",       "text"),
        ("Stundensatz *",     "stundensatz", "zahl"),
    ]
    def __init__(self, parent, app):
        super().__init__(parent, fg_color="transparent")
        self.app = app
        self._build()

    def _build(self):
        tb = ctk.CTkFrame(self, fg_color="transparent")
        tb.pack(fill="x", padx=20, pady=(16,8))
        ctk.CTkLabel(tb, text="Kundenstamm",
                     font=ctk.CTkFont(size=20, weight="bold")).pack(side="left")
        ctk.CTkButton(tb, text="+ Neuer Kunde", width=130,
                      command=self._neu).pack(side="right")
        self.liste = TabelleWidget(
            self,
            ("name","firma","ort","land","stundensatz"),
            ("Name","Firma","Ort","Land","Stundensatz"),
            name="kunden", gewichte=(1.4, 1.7, 1.0, 1.1, 1.0),
            on_doppelklick=self._bearbeiten,
            aktionen=[("Bearbeiten",self._bearbeiten),
                      ("Löschen",   self._loeschen)])
        self.liste.pack(fill="both", expand=True, padx=20, pady=8)

    def aktualisieren(self):
        waehrung = hole_waehrung()
        with db_connect() as conn:
            rows = conn.execute(
                "SELECT id,name,firma,ort,land,stundensatz FROM kunden ORDER BY name"
            ).fetchall()
        self.liste.setze_daten([
            (r["id"], r["name"], r["firma"] or "", r["ort"] or "",
             r["land"] or "", f"{r['stundensatz']:.2f} {waehrung}/h")
            for r in rows])

    def _neu(self):
        KundeDialog(self.winfo_toplevel(), "Neuer Kunde", self.FELDER,
                    callback=self._speichern_neu)

    def _bearbeiten(self, rid):
        with db_connect() as conn:
            r = conn.execute("SELECT * FROM kunden WHERE id=?",(rid,)).fetchone()
        if r:
            KundeDialog(self.winfo_toplevel(), "Kunde bearbeiten",
                        self.FELDER, werte=dict(r),
                        callback=lambda d: self._speichern_update(rid, d))

    def _loeschen(self, rid):
        if messagebox.askyesno("Löschen",
                "Kunden und alle zugehörigen Posten löschen?"):
            with db_connect() as conn:
                conn.execute("DELETE FROM kunden WHERE id=?",(rid,))
            self.aktualisieren(); self.app.aktualisiere_alle()

    def _speichern_neu(self, d):
        if not d.get("name"):
            messagebox.showerror("Fehler","Name ist Pflichtfeld."); return
        with db_connect() as conn:
            conn.execute(
                "INSERT INTO kunden(name,firma,adresse,plz,ort,land,email,stundensatz)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (d["name"],d["firma"],d["adresse"],d["plz"],
                 d["ort"],d["land"],d["email"],d["stundensatz"]))
        self.aktualisieren()

    def _speichern_update(self, rid, d):
        with db_connect() as conn:
            conn.execute(
                "UPDATE kunden SET name=?,firma=?,adresse=?,plz=?,ort=?,"
                "land=?,email=?,stundensatz=? WHERE id=?",
                (d["name"],d["firma"],d["adresse"],d["plz"],
                 d["ort"],d["land"],d["email"],d["stundensatz"],rid))
        self.aktualisieren()


class KundeDialog(ctk.CTkToplevel):
    def __init__(self, parent, titel, felder, werte=None, callback=None):
        super().__init__(parent)
        self.title(titel); self.resizable(False,False)
        self.grab_set(); self.lift(); self.focus_force()
        self.callback = callback; self.entries = {}
        ctk.CTkLabel(self, text=titel,
                     font=ctk.CTkFont(size=15,weight="bold")).pack(
                     pady=(18,6), padx=24)
        sf = ctk.CTkScrollableFrame(self, width=380, height=400)
        sf.pack(padx=24, pady=8, fill="both", expand=True)
        for label, key, typ in felder:
            ctk.CTkLabel(sf, text=label, anchor="w").pack(fill="x",padx=4,pady=(8,1))
            e = ctk.CTkEntry(sf, placeholder_text=label)
            e.pack(fill="x", padx=4)
            if werte and werte.get(key) is not None:
                e.insert(0, str(werte[key]))
            self.entries[key] = (e, typ)
        bf = ctk.CTkFrame(self, fg_color="transparent")
        bf.pack(pady=(4,16), padx=24, fill="x")
        ctk.CTkButton(bf, text="Abbrechen", **BTN_OUTLINE,
                      command=self.destroy).pack(side="left",expand=True,padx=4)
        ctk.CTkButton(bf, text="Speichern",
                      command=self._speichern).pack(side="right",expand=True,padx=4)
        zentriere_fenster(self, 440, 560)

    def _speichern(self):
        data = {}
        for key, (widget, typ) in self.entries.items():
            val = widget.get().strip()
            if typ == "zahl":
                try: val = float(val.replace(",","."))
                except ValueError:
                    messagebox.showerror("Fehler",
                        f"'{key}' muss eine Zahl sein.", parent=self); return
            data[key] = val
        if self.callback: self.callback(data)
        self.destroy()


# ══════════════════════════════════════════════════════════════════════════════
# Posten-Seite  (Arbeiten + Pauschalen + Auslagen)
# ══════════════════════════════════════════════════════════════════════════════
class PostenSeite(ctk.CTkFrame):
    def __init__(self, parent, app):
        super().__init__(parent, fg_color="transparent")
        self.app = app; self._build()

    def _build(self):
        tb = ctk.CTkFrame(self, fg_color="transparent")
        tb.pack(fill="x", padx=20, pady=(16,8))
        ctk.CTkLabel(tb, text="Posten",
                     font=ctk.CTkFont(size=20, weight="bold")).pack(side="left")

        # Neue-Posten-Buttons
        bf = ctk.CTkFrame(tb, fg_color="transparent")
        bf.pack(side="right")
        ctk.CTkButton(bf, text="+ Arbeit",   width=100,
                      command=self._neu_arbeit).pack(side="left", padx=3)
        ctk.CTkButton(bf, text="+ Pauschale", width=110,
                      command=self._neu_pauschale).pack(side="left", padx=3)
        ctk.CTkButton(bf, text="+ Auslagen",  width=110,
                      command=self._neu_auslagen).pack(side="left", padx=3)

        # Kundenfilter
        kf = ctk.CTkFrame(self, fg_color="transparent")
        kf.pack(fill="x", padx=20, pady=(0,4))
        ctk.CTkLabel(kf, text="Kunde:").pack(side="left")
        self.kunde_var = ctk.StringVar(value="Alle Kunden")
        self.kunde_menu = ctk.CTkOptionMenu(
            kf, variable=self.kunde_var, values=["Alle Kunden"],
            command=lambda _: self.aktualisieren(), width=220)
        self.kunde_menu.pack(side="left", padx=8)

        self.liste = TabelleWidget(
            self,
            ("datum","kunde","typ","beschreibung","dauer","betrag","status"),
            ("Datum","Kunde","Typ","Beschreibung","Dauer","Betrag","Status"),
            name="posten", gewichte=(1.0, 1.4, 1.1, 3.0, 0.9, 1.1, 1.2),
            on_doppelklick=self._bearbeiten,
            aktionen=[("Bearbeiten",self._bearbeiten),
                      ("Löschen",   self._loeschen)])
        self.liste.pack(fill="both", expand=True, padx=20, pady=8)

    def aktualisieren(self):
        waehrung = hole_waehrung()
        with db_connect() as conn:
            kunden = conn.execute(
                "SELECT id,name FROM kunden ORDER BY name").fetchall()
            self._km = {k["name"]: k["id"] for k in kunden}
            namen = ["Alle Kunden"] + [k["name"] for k in kunden]
            self.kunde_menu.configure(values=namen)
            fid = self._km.get(self.kunde_var.get())
            sql = ("SELECT p.id,p.datum,k.name,p.typ,p.beschreibung,"
                   "p.dauer_min,p.betrag,p.abgerechnet,k.stundensatz"
                   " FROM posten p JOIN kunden k ON k.id=p.kunde_id")
            params = []
            if fid:
                sql += " WHERE p.kunde_id=?"; params.append(fid)
            sql += " ORDER BY p.datum DESC"
            rows = conn.execute(sql, params).fetchall()

        def _zeilen_betrag(r):
            if r["typ"] == "arbeit":
                return min_zu_h(r["dauer_min"]) * r["stundensatz"]
            return r["betrag"]

        typ_label = {"arbeit":"⏱ Arbeit","pauschale":"📋 Pauschal","auslagen":"🧾 Auslagen"}
        daten = [
            (r["id"], r["datum"], r["name"],
             typ_label.get(r["typ"], r["typ"]),
             r["beschreibung"],
             min_zu_hms(r["dauer_min"]) if r["typ"]=="arbeit" else "—",
             f"{_zeilen_betrag(r):.2f} {waehrung}",
             "✅ abgr." if r["abgerechnet"] else "⏳ offen")
            for r in rows]
        self.liste.setze_daten(daten)

    def _kunden_oder_abbruch(self):
        with db_connect() as conn:
            kunden = conn.execute(
                "SELECT id,name FROM kunden ORDER BY name").fetchall()
        if not kunden:
            messagebox.showinfo("Hinweis",
                "Bitte zuerst einen Kunden anlegen.")
        return kunden

    def _neu_arbeit(self):
        kunden = self._kunden_oder_abbruch()
        if kunden:
            PostenDialog(self.winfo_toplevel(), "Neue Arbeit",
                         kunden, typ="arbeit",
                         callback=self._speichern_neu)

    def _neu_pauschale(self):
        kunden = self._kunden_oder_abbruch()
        if kunden:
            PostenDialog(self.winfo_toplevel(), "Neue Pauschale",
                         kunden, typ="pauschale",
                         callback=self._speichern_neu)

    def _neu_auslagen(self):
        kunden = self._kunden_oder_abbruch()
        if kunden:
            PostenDialog(self.winfo_toplevel(), "Neue Auslagen",
                         kunden, typ="auslagen",
                         callback=self._speichern_neu)

    def _bearbeiten(self, rid):
        with db_connect() as conn:
            r = conn.execute(
                "SELECT p.*,k.name AS kunde_name FROM posten p"
                " JOIN kunden k ON k.id=p.kunde_id WHERE p.id=?",(rid,)
            ).fetchone()
            kunden = conn.execute(
                "SELECT id,name FROM kunden ORDER BY name").fetchall()
        if r:
            PostenDialog(self.winfo_toplevel(),
                         f"Posten bearbeiten ({r['typ']})",
                         kunden, typ=r["typ"], werte=dict(r),
                         callback=lambda d: self._speichern_update(rid,d))

    def _loeschen(self, rid):
        if messagebox.askyesno("Löschen","Posten löschen?"):
            with db_connect() as conn:
                conn.execute("DELETE FROM posten WHERE id=?",(rid,))
            self.aktualisieren()

    def _speichern_neu(self, d):
        with db_connect() as conn:
            conn.execute(
                "INSERT INTO posten(kunde_id,datum,beschreibung,typ,dauer_min,betrag)"
                " VALUES(?,?,?,?,?,?)",
                (d["kunde_id"],d["datum"],d["beschreibung"],
                 d["typ"],int(d.get("dauer_min",0)),float(d.get("betrag",0))))
        self.aktualisieren()

    def _speichern_update(self, rid, d):
        with db_connect() as conn:
            conn.execute(
                "UPDATE posten SET kunde_id=?,datum=?,beschreibung=?,"
                "typ=?,dauer_min=?,betrag=? WHERE id=?",
                (d["kunde_id"],d["datum"],d["beschreibung"],
                 d["typ"],int(d.get("dauer_min",0)),float(d.get("betrag",0)),rid))
        self.aktualisieren()


class PostenDialog(ctk.CTkToplevel):
    """Dialog für Arbeit, Pauschale oder Auslagen."""
    def __init__(self, parent, titel, kunden, typ="arbeit",
                 werte=None, callback=None):
        super().__init__(parent)
        self.title(titel); self.resizable(False, False)
        self.grab_set(); self.lift(); self.focus_force()
        self.typ = typ; self.callback = callback
        self.kunden_map = {k["name"]: k["id"] for k in kunden}

        ctk.CTkLabel(self, text=titel,
                     font=ctk.CTkFont(size=15, weight="bold")).pack(
                     pady=(18,6), padx=24)
        frame = ctk.CTkFrame(self, fg_color="transparent")
        frame.pack(padx=24, pady=4, fill="both")

        # Datum
        ctk.CTkLabel(frame, text="Datum (JJJJ-MM-TT) *",
                     anchor="w").pack(fill="x", pady=(8,1))
        self.datum_e = ctk.CTkEntry(frame)
        self.datum_e.pack(fill="x")
        self.datum_e.insert(0, werte["datum"] if werte and werte.get("datum")
                            else str(date.today()))

        # Beschreibung
        ctk.CTkLabel(frame, text="Beschreibung *",
                     anchor="w").pack(fill="x", pady=(8,1))
        self.beschr = ctk.CTkTextbox(frame, height=80)
        self.beschr.pack(fill="x")
        if werte and werte.get("beschreibung"):
            self.beschr.insert("0.0", werte["beschreibung"])

        # Typ-spezifische Felder
        if typ == "arbeit":
            ctk.CTkLabel(frame, text="Dauer in Minuten *",
                         anchor="w").pack(fill="x", pady=(8,1))
            self.dauer_e = ctk.CTkEntry(frame, placeholder_text="60")
            self.dauer_e.pack(fill="x")
            if werte and werte.get("dauer_min") is not None:
                self.dauer_e.insert(0, str(werte["dauer_min"]))
            schnell = ctk.CTkFrame(frame, fg_color="transparent")
            schnell.pack(fill="x", pady=(4,0))
            for m in [15,30,45,60,90,120]:
                ctk.CTkButton(schnell, text=f"{m}min", width=55, height=26,
                              **BTN_OUTLINE,
                              command=lambda mv=m: self._setze_dauer(mv)
                              ).pack(side="left", padx=2)
        else:
            waehrung = hole_waehrung()
            lbl = "Betrag pauschal" if typ=="pauschale" else "Betrag Auslagen"
            ctk.CTkLabel(frame, text=f"{lbl} ({waehrung}) *",
                         anchor="w").pack(fill="x", pady=(8,1))
            self.betrag_e = ctk.CTkEntry(frame, placeholder_text="0.00")
            self.betrag_e.pack(fill="x")
            if werte and werte.get("betrag") is not None:
                self.betrag_e.insert(0, f"{werte['betrag']:.2f}")

        # Kunde
        ctk.CTkLabel(frame, text="Kunde *",
                     anchor="w").pack(fill="x", pady=(8,1))
        namen = [k["name"] for k in kunden]
        vorauswahl = namen[0] if namen else ""
        if werte and werte.get("kunde_name"):
            vorauswahl = werte["kunde_name"]
        self.kunde_var = ctk.StringVar(value=vorauswahl)
        ctk.CTkOptionMenu(frame, variable=self.kunde_var,
                          values=namen).pack(fill="x")

        bf = ctk.CTkFrame(self, fg_color="transparent")
        bf.pack(pady=(8,16), padx=24, fill="x")
        ctk.CTkButton(bf, text="Abbrechen", **BTN_OUTLINE,
                      command=self.destroy).pack(side="left",expand=True,padx=4)
        ctk.CTkButton(bf, text="Speichern",
                      command=self._speichern).pack(side="right",expand=True,padx=4)
        zentriere_fenster(self, 440, 500)

    def _setze_dauer(self, m):
        self.dauer_e.delete(0,"end"); self.dauer_e.insert(0,str(m))

    def _speichern(self):
        datum  = self.datum_e.get().strip()
        beschr = self.beschr.get("0.0","end").strip()
        kid    = self.kunden_map.get(self.kunde_var.get())
        if not datum or not beschr or not kid:
            messagebox.showerror("Fehler",
                "Bitte alle Pflichtfelder ausfüllen.", parent=self); return
        d = {"datum":datum,"beschreibung":beschr,
             "kunde_id":kid,"typ":self.typ,"dauer_min":0,"betrag":0}
        if self.typ == "arbeit":
            try: d["dauer_min"] = float(self.dauer_e.get().replace(",","."))
            except ValueError:
                messagebox.showerror("Fehler","Dauer muss eine Zahl sein.",
                                     parent=self); return
        else:
            try: d["betrag"] = float(self.betrag_e.get().replace(",","."))
            except ValueError:
                messagebox.showerror("Fehler","Betrag muss eine Zahl sein.",
                                     parent=self); return
        if self.callback: self.callback(d)
        self.destroy()


# ══════════════════════════════════════════════════════════════════════════════
# Übersichts-Seite
# ══════════════════════════════════════════════════════════════════════════════
class UebersichtSeite(ctk.CTkFrame):
    def __init__(self, parent, app):
        super().__init__(parent, fg_color="transparent")
        self.app = app; self._build()

    def _build(self):
        tb = ctk.CTkFrame(self, fg_color="transparent")
        tb.pack(fill="x", padx=20, pady=(16,8))
        ctk.CTkLabel(tb, text="Gesamtübersicht",
                     font=ctk.CTkFont(size=20, weight="bold")).pack(side="left")

        self.filter_var = ctk.StringVar(value="offen")
        for val, label in [("offen","Offen"),("abgerechnet","Abgerechnet"),
                           ("alle","Alle")]:
            ctk.CTkRadioButton(tb, text=label, variable=self.filter_var,
                               value=val, command=self.aktualisieren
                               ).pack(side="right", padx=8)
        ctk.CTkLabel(tb, text="Anzeigen:").pack(side="right", padx=(16,4))

        # Statistik-Karten
        sf = ctk.CTkFrame(self, fg_color="transparent")
        sf.pack(fill="x", padx=20, pady=(0,8))
        self.stat_labels = {}
        for key, titel in [("stunden","Gesamtzeit"),("betrag","Gesamtbetrag"),
                           ("anzahl","Einträge")]:
            card = ctk.CTkFrame(sf, corner_radius=10)
            card.pack(side="left", expand=True, fill="x", padx=6, pady=4)
            ctk.CTkLabel(card, text=titel, font=ctk.CTkFont(size=12),
                         text_color="gray").pack(pady=(10,2))
            lbl = ctk.CTkLabel(card, text="—",
                               font=ctk.CTkFont(size=22, weight="bold"))
            lbl.pack(pady=(0,10))
            self.stat_labels[key] = lbl

        # Kundenfilter
        kf = ctk.CTkFrame(self, fg_color="transparent")
        kf.pack(fill="x", padx=20, pady=(0,4))
        ctk.CTkLabel(kf, text="Kunde:").pack(side="left")
        self.kunde_var = ctk.StringVar(value="Alle Kunden")
        self.kunde_menu = ctk.CTkOptionMenu(
            kf, variable=self.kunde_var, values=["Alle Kunden"],
            command=lambda _: self.aktualisieren(), width=220)
        self.kunde_menu.pack(side="left", padx=8)

        self.liste = TabelleWidget(
            self,
            ("datum","kunde","typ","beschreibung","dauer","betrag","status"),
            ("Datum","Kunde","Typ","Beschreibung","Dauer","Betrag","Status"),
            name="uebersicht", gewichte=(1.0, 1.4, 1.1, 3.0, 0.9, 1.1, 1.2))
        self.liste.pack(fill="both", expand=True, padx=20, pady=8)

    def aktualisieren(self):
        waehrung = hole_waehrung()
        with db_connect() as conn:
            kunden = conn.execute(
                "SELECT id,name FROM kunden ORDER BY name").fetchall()
            namen = ["Alle Kunden"] + [k["name"] for k in kunden]
            self.kunde_menu.configure(values=namen)
            fid = next((k["id"] for k in kunden
                        if k["name"]==self.kunde_var.get()), None)
            f = self.filter_var.get()
            where, params = [], []
            if f=="offen": where.append("p.abgerechnet=0")
            elif f=="abgerechnet": where.append("p.abgerechnet=1")
            if fid: where.append("p.kunde_id=?"); params.append(fid)
            sql = ("SELECT p.id,p.datum,k.name,p.typ,p.beschreibung,"
                   "p.dauer_min,p.betrag,p.abgerechnet,k.stundensatz"
                   " FROM posten p JOIN kunden k ON k.id=p.kunde_id")
            if where: sql += " WHERE " + " AND ".join(where)
            sql += " ORDER BY p.datum DESC"
            rows = conn.execute(sql, params).fetchall()

        def _betrag(r):
            if r["typ"]=="arbeit": return min_zu_h(r["dauer_min"])*r["stundensatz"]
            return r["betrag"]

        gesamt_min = sum(r["dauer_min"] for r in rows if r["typ"]=="arbeit")
        gesamt_eur = sum(_betrag(r) for r in rows)
        self.stat_labels["stunden"].configure(text=min_zu_hms(gesamt_min))
        self.stat_labels["betrag"].configure(
            text=f"{gesamt_eur:.2f} {waehrung}")
        self.stat_labels["anzahl"].configure(text=str(len(rows)))

        typ_label = {"arbeit":"⏱","pauschale":"📋","auslagen":"🧾"}
        daten = [
            (r["id"], r["datum"], r["name"],
             typ_label.get(r["typ"],"?"),
             r["beschreibung"],
             min_zu_hms(r["dauer_min"]) if r["typ"]=="arbeit" else "—",
             f"{_betrag(r):.2f} {waehrung}",
             "✅" if r["abgerechnet"] else "⏳")
            for r in rows]
        self.liste.setze_daten(daten)


# ══════════════════════════════════════════════════════════════════════════════
# Rechnungs-Liste
# ══════════════════════════════════════════════════════════════════════════════
class RechnungsListeSeite(ctk.CTkFrame):
    def __init__(self, parent, app):
        super().__init__(parent, fg_color="transparent")
        self.app = app; self._build()

    def _build(self):
        tb = ctk.CTkFrame(self, fg_color="transparent")
        tb.pack(fill="x", padx=20, pady=(16,8))
        ctk.CTkLabel(tb, text="Rechnungen",
                     font=ctk.CTkFont(size=20, weight="bold")).pack(side="left")
        ctk.CTkButton(tb, text="+ Neue Rechnung", width=150,
                      command=self._neue_rechnung).pack(side="right")

        self.liste = TabelleWidget(
            self,
            ("nummer","datum","kunde","betrag","bezahlt","storniert","pdf"),
            ("Nummer","Datum","Kunde","Betrag (netto)","Bezahlt","Status","PDF"),
            name="rechnungen", gewichte=(1.5, 1.15, 1.6, 1.5, 0.85, 1.0, 0.6),
            aktionen=[("PDF",         self._pdf_oeffnen),
                      ("Bezahlt ✓",   self._bezahlt_toggle),
                      ("Stornieren",  self._stornieren),
                      ("Löschen",     self._loeschen)])
        self.liste.pack(fill="both", expand=True, padx=20, pady=8)

    def aktualisieren(self):
        waehrung = hole_waehrung()
        with db_connect() as conn:
            rows = conn.execute(
                "SELECT r.id,r.nummer,r.datum,k.name,r.betrag_netto,"
                "r.bezahlt,r.storniert,r.pdf_pfad"
                " FROM rechnungen r JOIN kunden k ON k.id=r.kunde_id"
                " ORDER BY r.id DESC").fetchall()
        daten = [
            (r["id"], r["nummer"], r["datum"], r["name"],
             f"{r['betrag_netto']:.2f} {waehrung}",
             "✅" if r["bezahlt"] else "—",
             "🚫 storn." if r["storniert"] else "✓ aktiv",
             "✅" if r["pdf_pfad"] and os.path.exists(r["pdf_pfad"]) else "—")
            for r in rows]
        self.liste.setze_daten(daten)

    def _neue_rechnung(self):
        RechnungErstellenDialog(self.winfo_toplevel(), self.app)

    def _pdf_oeffnen(self, rid):
        with db_connect() as conn:
            r = conn.execute(
                "SELECT pdf_pfad FROM rechnungen WHERE id=?",(rid,)).fetchone()
        pfad = r["pdf_pfad"] if r else None
        if not (pfad and os.path.exists(pfad)):
            # PDF fehlt (z. B. gelöscht): aus den gespeicherten Daten neu erzeugen
            pfad = _pdf_aus_rechnung(rid, parent=self.winfo_toplevel())
        if pfad and os.path.exists(pfad):
            subprocess.run(["open", pfad])
        else:
            messagebox.showinfo("Hinweis","PDF nicht gefunden.")

    def _bezahlt_toggle(self, rid):
        with db_connect() as conn:
            r = conn.execute(
                "SELECT bezahlt FROM rechnungen WHERE id=?",(rid,)).fetchone()
            neu = 0 if r["bezahlt"] else 1
            conn.execute(
                "UPDATE rechnungen SET bezahlt=? WHERE id=?",(neu,rid))
        self.aktualisieren()

    def _stornieren(self, rid):
        with db_connect() as conn:
            r = conn.execute(
                "SELECT storniert,nummer FROM rechnungen WHERE id=?",(rid,)
            ).fetchone()
        if r["storniert"]:
            if messagebox.askyesno("Bereits storniert",
                    f"Rechnung {r['nummer']} ist bereits storniert.\n\n"
                    "Storno-PDF (mit Vermerk) erneut erstellen und öffnen?"):
                self._erstelle_storno_pdf(rid)
            return
        if not messagebox.askyesno("Stornieren",
                f"Rechnung {r['nummer']} stornieren?\n\n"
                "Die Posten werden wieder als offen markiert.\n"
                "Ein Stornoexport (PDF mit Vermerk) bleibt möglich."):
            return
        with db_connect() as conn:
            # Stand vor dem Lösen der Posten festhalten (ältere Rechnungen ohne
            # Schnappschuss), damit das Storno-PDF den echten Inhalt zeigt.
            if not conn.execute("SELECT snapshot FROM rechnungen WHERE id=?",
                                (rid,)).fetchone()["snapshot"]:
                _snapshot_speichern(conn, rid)
            conn.execute(
                "UPDATE rechnungen SET storniert=1 WHERE id=?",(rid,))
            conn.execute(
                "UPDATE posten SET abgerechnet=0, rechnung_id=NULL"
                " WHERE rechnung_id=?",(rid,))
        # Storno-PDF anbieten
        if messagebox.askyesno("Storno-PDF",
                "Storno-PDF (mit Vermerk) jetzt erstellen?"):
            self._erstelle_storno_pdf(rid)
        self.aktualisieren(); self.app.aktualisiere_alle()

    def _erstelle_storno_pdf(self, rid):
        pfad = _pdf_aus_rechnung(rid, storniert_override=True,
                                 parent=self.winfo_toplevel())
        if pfad and os.path.exists(pfad):
            subprocess.run(["open", pfad])

    def _loeschen(self, rid):
        if messagebox.askyesno("Löschen",
                "Rechnung löschen? Posten werden wieder als offen markiert."):
            with db_connect() as conn:
                conn.execute(
                    "UPDATE posten SET abgerechnet=0, rechnung_id=NULL"
                    " WHERE rechnung_id=?",(rid,))
                conn.execute("DELETE FROM rechnungen WHERE id=?",(rid,))
            self.aktualisieren(); self.app.aktualisiere_alle()


# ══════════════════════════════════════════════════════════════════════════════
# PDF aus Template erzeugen  –  Renderer: html_pdf.py (nur reportlab)
# ══════════════════════════════════════════════════════════════════════════════
def _dateiname_teil(s):
    return re.sub(r"[^\w.\-]+", "_", str(s)).strip("_") or "x"


def _datum_de(s):
    """'2026-11-03' (so liegt es in der Datenbank) -> '03.11.2026' (für die Rechnung).
    Alles, was nicht wie JJJJ-MM-TT aussieht, bleibt unverändert."""
    m = re.match(r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})\s*$", str(s or ""))
    if not m:
        return str(s or "")
    return f"{int(m.group(3)):02d}.{int(m.group(2)):02d}.{m.group(1)}"


def _laufnummer(nummer):
    """Letzte Zahl der Rechnungsnummer, mindestens 3-stellig: 'RE-2026-0017' -> '017'."""
    m = re.search(r"(\d+)\D*$", str(nummer or ""))
    if not m:
        return _dateiname_teil(nummer)
    return f"{int(m.group(1)):03d}"


def _kundenname_datei(k):
    """Kundenname für den Dateinamen: ohne unzulässige Zeichen, höchstens 30 Zeichen."""
    name = (k.get("name") or k.get("firma") or "") if k else ""
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", str(name))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:30].strip(" .")


def _rechnung_dateiname(nummer, kunde, storno=False):
    """'017 Max Muster.pdf' (Storno: '017 Max Muster_STORNO.pdf')."""
    lauf, name = _laufnummer(nummer), _kundenname_datei(kunde)
    basis = f"{lauf} {name}" if name else lauf
    return basis + ("_STORNO" if storno else "") + ".pdf"


def _eindeutiger_pfad(pfad, rid):
    """Hängt ' (2)', ' (3)' … an, falls die Datei zu einer ANDEREN Rechnung gehört.
    Die eigene Datei einer Rechnung wird bei einem erneuten Export überschrieben."""
    basis, ext = os.path.splitext(pfad)
    kandidat, n = pfad, 1
    while os.path.exists(kandidat):
        with db_connect() as conn:
            fremd = conn.execute(
                "SELECT 1 FROM rechnungen WHERE pdf_pfad=? AND id<>?",
                (kandidat, rid)).fetchone()
        if not fremd:
            break
        n += 1
        kandidat = f"{basis} ({n}){ext}"
    return kandidat


def _iban_gueltig(iban):
    """IBAN ohne Leerzeichen (Großbuchstaben) oder None, wenn Aufbau/Prüfziffer falsch."""
    iban = re.sub(r"\s+", "", str(iban or "")).upper()
    if not re.fullmatch(r"[A-Z]{2}\d{2}[A-Z0-9]{11,30}", iban):
        return None
    zahl = "".join(str(int(c, 36)) for c in iban[4:] + iban[:4])
    return iban if int(zahl) % 97 == 1 else None


def _epc_qr(absender, betrag, waehrung, nummer):
    """Inhalt eines EPC-QR-Codes ('GiroCode') für eine SEPA-Überweisung.
    Rückgabe: (Text oder None, Hinweis oder None).  Der EPC-Standard kennt nur Euro:
    bei anderen Währungen gibt es bewusst keinen Code (und keinen Hinweis)."""
    if str(waehrung).strip().upper() != "EUR":
        return None, None
    iban = _iban_gueltig(absender.get("iban"))
    name = re.sub(r"[\r\n]+", " ", str(absender.get("name") or absender.get("firma") or "")).strip()
    if not iban:
        return None, ("QR-Code nicht erstellt: Die IBAN in den Einstellungen "
                      "fehlt oder ist ungültig.")
    if not name:
        return None, "QR-Code nicht erstellt: In den Einstellungen fehlt Ihr Name."
    if not (0.01 <= float(betrag) <= 999999999.99):
        return None, None
    zweck = re.sub(r"[\r\n]+", " ", str(nummer)).strip()      # Rechnungsnummer wie auf der Rechnung
    zeilen = ["BCD", "002", "1", "SCT", "",      # Kennung, Version, UTF-8, SEPA, (BIC leer)
              name[:70], iban, f"EUR{float(betrag):.2f}",
              "", "", zweck[:140]]
    return "\n".join(zeilen), None


def _qr_png(daten, pfad, modul=12, rand=4):
    """Schreibt den QR-Code (Fehlerkorrektur M) als PNG; nutzt den Encoder von reportlab."""
    from reportlab.graphics.barcode.qrencoder import QRCode, QRErrorCorrectLevel
    from PIL import Image, ImageDraw
    qr = QRCode(None, QRErrorCorrectLevel.M)
    qr.addData(daten)
    qr.make()
    n = qr.getModuleCount()
    px = (n + 2 * rand) * modul
    img = Image.new("L", (px, px), 255)
    d = ImageDraw.Draw(img)
    for zeile in range(n):
        for spalte in range(n):
            if qr.isDark(zeile, spalte):
                x, y = (spalte + rand) * modul, (zeile + rand) * modul
                d.rectangle([x, y, x + modul - 1, y + modul - 1], fill=0)
    img.save(pfad)
    return pfad


def _qr_einfuegen(html):
    """Für Templates ohne eigenen QR-Platzhalter: QR-Code rechtsbündig hinter den
    Bankdaten (Absatz mit 'Verwendungszweck', sonst 'Bitte überweisen') einsetzen."""
    block = ('<div class="qrcode" style="text-align:right; margin: 10pt 0 6pt 0">'
             '{{qr_code}}<br><span style="font-size:7.5pt; color:#666666">'
             'Mit der Banking-App scannen</span></div>\n')
    for muster in (r"Verwendungszweck", r"Bitte\s+überweisen"):
        m = re.search(muster, html, re.I)
        if m:
            ende = re.search(r"</p\s*>", html[m.end():], re.I)
            if ende:
                pos = m.end() + ende.end()
                return html[:pos] + "\n" + block + html[pos:]
    bodies = list(re.finditer(r"</body\s*>", html, re.I))
    pos = bodies[-1].start() if bodies else len(html)
    return html[:pos] + block + html[pos:]


def _baue_tags(r, k, absender, posten, waehrung, ist_storniert):
    """Platzhalter-Werte für ein Template.
    r / k / posten dürfen sqlite3.Row oder dict sein.
    Rückgabe: (tags, raw_keys) – die raw_keys enthalten fertiges HTML."""
    satz = float(k["stundensatz"] or 0)
    w = _esc(str(waehrung))

    def html(text):
        return _esc(str(text if text is not None else "")).replace("\n", "<br>")

    def betrag(p):
        if p["typ"] == "arbeit":
            return min_zu_h(p["dauer_min"] or 0) * satz
        return float(p["betrag"] or 0)

    leistungen = [p for p in posten if p["typ"] in ("arbeit", "pauschale")]
    auslagen   = [p for p in posten if p["typ"] == "auslagen"]

    l_html, l_netto, gesamt_min = "", 0.0, 0
    for p in leistungen:
        b = betrag(p)
        l_netto += b
        gesamt_min += int(p["dauer_min"] or 0)
        if p["typ"] == "arbeit":
            dauer = min_zu_hms(p["dauer_min"] or 0)
            satz_s = f"{satz:.2f}&nbsp;{w}/h"
        else:
            dauer, satz_s = "pauschal", "—"
        l_html += (f"<tr><td>{html(_datum_de(p['datum']))}</td>"
                   f"<td>{html(p['beschreibung'])}</td>"
                   f"<td style='text-align:right'>{dauer}</td>"
                   f"<td style='text-align:right'>{satz_s}</td>"
                   f"<td style='text-align:right'>{b:.2f}&nbsp;{w}</td></tr>\n")

    a_html, a_summe = "", 0.0
    for p in auslagen:
        b = float(p["betrag"] or 0)
        a_summe += b
        a_html += (f"<tr><td>{html(_datum_de(p['datum']))}</td>"
                   f"<td>{html(p['beschreibung'])}</td>"
                   f"<td style='text-align:right'>{b:.2f}&nbsp;{w}</td></tr>\n")

    netto  = l_netto + a_summe
    mwst_p = float(r["mwst_prozent"] or 0)
    mwst_b = netto * mwst_p / 100.0
    brutto = netto + mwst_b
    ab = absender or {}
    bem = (r["bemerkung"] or "").strip() if "bemerkung" in r.keys() else ""
    # QR-Code zum Bezahlen (nicht bei stornierten Rechnungen)
    qr_text, qr_hinweis = ((None, None) if ist_storniert
                           else _epc_qr(ab, brutto, waehrung, r["nummer"]))

    tags = {
        # Bedingungen
        "storniert":         bool(ist_storniert),
        "hat_auslagen":      bool(auslagen),
        "hat_leistungen":    bool(leistungen),
        "hat_bemerkung":     bool(bem),
        "bemerkung":         bem,
        "hat_qr":            bool(qr_text),
        "qr_payload":        qr_text or "",
        "qr_hinweis":        qr_hinweis or "",
        # Rechnung
        "rechnung_nummer":   r["nummer"],
        "rechnung_laufnummer": _laufnummer(r["nummer"]),
        "rechnung_datum":    _datum_de(r["datum"]),
        "waehrung":          waehrung,
        "gesamt_stunden":    min_zu_hms(gesamt_min),
        "leistungen":        l_html,
        "auslagen":          a_html,
        "leistungen_netto":  f"{l_netto:.2f}",
        "auslagen_summe":    f"{a_summe:.2f}",
        "gesamt_netto":      f"{netto:.2f}",
        "mwst_prozent":      f"{mwst_p:g}",
        "mwst_betrag":       f"{mwst_b:.2f}",
        "gesamt_brutto":     f"{brutto:.2f}",
        # Kunde
        "kunde_name":        k["name"]    or "",
        "kunde_firma":       k["firma"]   or "",
        "kunde_adresse":     k["adresse"] or "",
        "kunde_plz":         k["plz"]     or "",
        "kunde_ort":         k["ort"]     or "",
        "kunde_land":        k["land"]    or "",
        "kunde_email":       k["email"]   or "",
        "kunde_stundensatz": f"{satz:.2f}",
        # Absender
        "absender_name":     ab.get("name", ""),
        "absender_firma":    ab.get("firma", ""),
        "absender_adresse":  ab.get("adresse", ""),
        "absender_plz":      ab.get("plz", ""),
        "absender_ort":      ab.get("ort", ""),
        "absender_land":     ab.get("land", ""),
        "absender_email":    ab.get("email", ""),
        "absender_iban":     ab.get("iban", ""),
        "absender_bic":      ab.get("bic", ""),
        "absender_steuernr": ab.get("steuernr", ""),
    }
    return tags, {"leistungen", "auslagen"}


def beispiel_tags(storniert=False):
    """Beispielrechnung für die Vorschau (mit echten Absenderdaten, falls eingetragen)."""
    try:
        ab = json.loads(hole_einstellung("absender", "{}"))
    except Exception:
        ab = {}
    muster = {"name": "Erika Beispiel", "firma": "Beispiel Consulting",
              "adresse": "Musterweg 1", "plz": "10115", "ort": "Berlin",
              "land": "Deutschland", "email": "erika@beispiel.example",
              "iban": "DE02 1203 0000 0000 2020 51", "bic": "BYLADEM1001",
              "steuernr": "12/345/67890"}
    muster.update({key: v for key, v in ab.items() if v})
    heute = str(date.today())
    kunde = {"name": "Max Mustermann", "firma": "Mustermann GmbH",
             "adresse": "Hauptstraße 12", "plz": "8001", "ort": "Zürich",
             "land": "Schweiz", "email": "max@mustermann.example",
             "stundensatz": 95.0}
    rechnung = {"nummer": "RE-VORSCHAU", "datum": heute, "mwst_prozent": 19.0,
                "bemerkung": "Vielen Dank für den Auftrag. Die Leistungen wurden "
                             "wie besprochen erbracht."}
    posten = [
        {"typ": "arbeit", "datum": heute, "dauer_min": 90, "betrag": 0,
         "beschreibung": "Beratungsgespräch und Konzept"},
        {"typ": "arbeit", "datum": heute, "dauer_min": 240, "betrag": 0,
         "beschreibung": "Umsetzung Kontaktformular inklusive Validierung, "
                         "Spam-Schutz und Tests in mehreren Browsern"},
        {"typ": "pauschale", "datum": heute, "dauer_min": 0, "betrag": 150.0,
         "beschreibung": "Reisepauschale"},
        {"typ": "auslagen", "datum": heute, "dauer_min": 0, "betrag": 42.5,
         "beschreibung": "Zugticket Berlin–Zürich"},
    ]
    return _baue_tags(rechnung, kunde, muster, posten, hole_waehrung(), storniert)


def _snapshot_speichern(conn, rid):
    """Hält Kunde, Absender, Währung und Posten einer Rechnung unveränderlich
    fest.  So bleiben spätere Exporte (z. B. Storno-PDF) identisch, auch wenn
    Kundendaten oder Posten danach geändert oder entkoppelt werden."""
    r = conn.execute("SELECT kunde_id FROM rechnungen WHERE id=?", (rid,)).fetchone()
    k = conn.execute("SELECT * FROM kunden WHERE id=?", (r["kunde_id"],)).fetchone()
    posten = conn.execute(
        "SELECT typ,datum,beschreibung,dauer_min,betrag FROM posten"
        " WHERE rechnung_id=? ORDER BY datum,typ,id", (rid,)).fetchall()
    cfg = conn.execute(
        "SELECT wert FROM einstellungen WHERE schluessel='absender'").fetchone()
    try:
        absender = json.loads(cfg["wert"]) if cfg else {}
    except Exception:
        absender = {}
    w = conn.execute(
        "SELECT wert FROM einstellungen WHERE schluessel='waehrung'").fetchone()
    snap = {"kunde": dict(k), "absender": absender,
            "waehrung": (w["wert"] if w and w["wert"] else "EUR"),
            "posten": [dict(p) for p in posten]}
    conn.execute("UPDATE rechnungen SET snapshot=? WHERE id=?",
                 (json.dumps(snap, ensure_ascii=False), rid))


def _leistungen_tabelle_entfernen(html):
    """Entfernt die Tabelle mit {{leistungen}} samt direkt davor stehender
    Überschrift."""
    m = re.search(r"\{\{\s*leistungen\s*\}\}", html)
    if not m:
        return html
    tabellen = list(re.finditer(r"<table\b", html[:m.start()], re.I))
    if not tabellen:
        return html
    start = tabellen[-1].start()
    if re.search(r"</table\s*>", html[start:m.start()], re.I):
        return html                      # Platzhalter liegt nicht in dieser Tabelle
    ende = re.search(r"</table\s*>", html[m.end():], re.I)
    if not ende:
        return html
    end = m.end() + ende.end()
    mh = re.search(r"<h([1-6])\b[^>]*>(?:(?!</h\1\s*>).)*</h\1\s*>\s*$",
                   html[:start], re.I | re.S)
    if mh:
        start = mh.start()
    return html[:start] + html[end:]


def _leistungen_ausblenden(html):
    """Für Templates ohne eigenen Baustein hat_leistungen: Leistungs-Tabelle samt
    Überschrift sowie die Summenzeilen 'Gesamtzeit' / 'Leistungen netto' entfernen."""
    html = _leistungen_tabelle_entfernen(html)
    return re.sub(r"<tr\b[^>]*>(?:(?!</tr\s*>).)*?"
                  r"\{\{\s*(?:gesamt_stunden|leistungen_netto)\s*\}\}"
                  r"(?:(?!</tr\s*>).)*</tr\s*>[ \t]*\n?", "", html, flags=re.I | re.S)


def _bemerkung_einfuegen(html):
    """Setzt die Bemerkung vor den Absatz 'Bitte überweisen …' (für Templates
    ohne eigenen Platzhalter bemerkung)."""
    block = '<p class="bemerkung">{{bemerkung}}</p>\n'
    m = re.search(r"Bitte\s+überweisen", html, re.I)
    if m:
        ps = list(re.finditer(r"<p\b", html[:m.start()], re.I))
        if ps and not re.search(r"</p\s*>", html[ps[-1].start():m.start()], re.I):
            pos = ps[-1].start()
        else:
            pos = m.start()
    else:
        bodies = list(re.finditer(r"</body\s*>", html, re.I))
        pos = bodies[-1].start() if bodies else len(html)
    return html[:pos] + block + html[pos:]


def _render_template_pdf_basis(tmpl_name, tags, raw, pdf_pfad, titel="", parent=None):
    """Template laden, Platzhalter füllen, PDF schreiben.  True bei Erfolg.
    Fehler im eigenen Template führen zum eingebauten Standard-Layout
    (mit deutlichem Hinweis) – eine Rechnung soll nie am Template scheitern."""
    if render_html_pdf is None:
        messagebox.showerror("Datei fehlt",
            "Die Datei html_pdf.py fehlt im Programmordner.\n"
            "Sie gehört zum Rechnungsprogramm und muss im selben Ordner "
            "wie rechnungsprogramm.py liegen.", parent=parent)
        return False
    pfad = template_pfad(tmpl_name)
    try:
        with open(pfad, encoding="utf-8") as f:
            html = f.read()
    except OSError as e:
        messagebox.showerror("Template fehlt",
            f"Template '{tmpl_name}' konnte nicht gelesen werden:\n{e}",
            parent=parent)
        return False

    # Templates ohne die neuen Bausteine trotzdem sinnvoll behandeln
    if (not tags.get("hat_leistungen", True)
            and not re.search(r"\{\{\s*[#^]\s*hat_leistungen", html)):
        html = _leistungen_ausblenden(html)
    if (tags.get("hat_bemerkung")
            and not re.search(r"\{\{\s*[#^]?\s*(?:hat_)?bemerkung\s*\}\}", html)):
        html = _bemerkung_einfuegen(html)
    if (tags.get("hat_qr")
            and not re.search(r"\{\{\s*[#^]?\s*(?:hat_)?qr(?:_code|_pfad)?\s*\}\}", html)):
        html = _qr_einfuegen(html)

    gefuellt = fill_template(html, tags, raw)
    offen    = unresolved_tags(gefuellt)
    ordner   = [TMPL_DIR, APP_DIR]
    try:
        warn = render_html_pdf(gefuellt, pdf_pfad, base_dirs=ordner, title=titel)
    except Exception as e:
        try:
            std = fill_template(STANDARD_TEMPLATE, tags, raw)
            render_html_pdf(std, pdf_pfad, base_dirs=ordner, title=titel)
        except Exception as e2:
            messagebox.showerror("PDF-Fehler",
                f"Die PDF-Datei konnte nicht erstellt werden:\n{e2}",
                parent=parent)
            return False
        messagebox.showwarning("Fehler im Template",
            f"Das Template '{tmpl_name}' konnte nicht verarbeitet werden:\n"
            f"{type(e).__name__}: {e}\n\n"
            "Die Rechnung wurde stattdessen mit dem eingebauten "
            "Standard-Layout erstellt.", parent=parent)
        return True

    hinweise = []
    if offen:
        hinweise.append("Unbekannte Platzhalter im Template (Tippfehler?):\n"
                        + ", ".join(offen))
    hinweise += warn
    if hinweise:
        messagebox.showwarning("Hinweis zum Template",
                               "\n\n".join(hinweise), parent=parent)
    return True


def _render_template_pdf(tmpl_name, tags, raw, pdf_pfad, titel="", parent=None):
    """Wie _render_template_pdf_basis, stellt vorher das QR-Bild bereit (nur
    vorübergehend in einem Temp-Ordner) und meldet Probleme mit dem QR-Code."""
    tags, raw = dict(tags), set(raw)
    raw.add("qr_code")
    tags["qr_code"], tags["qr_pfad"] = "", ""
    hinweis, tmp = tags.get("qr_hinweis") or "", None
    if tags.get("hat_qr") and tags.get("qr_payload"):
        try:
            tmp = tempfile.mkdtemp(prefix="rp_qr_")
            png = _qr_png(tags["qr_payload"], os.path.join(tmp, "qr.png"))
            tags["qr_pfad"] = png
            tags["qr_code"] = f'<img src="{_esc(png)}" width="3cm">'
        except Exception as e:
            tags["hat_qr"] = False
            hinweis = f"QR-Code konnte nicht erstellt werden: {e}"
    else:
        tags["hat_qr"] = False
    try:
        ok = _render_template_pdf_basis(tmpl_name, tags, raw, pdf_pfad, titel, parent)
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    if ok and hinweis:
        messagebox.showwarning("QR-Code", hinweis, parent=parent)
    return ok


def _pdf_aus_rechnung(rid, tmpl_name=None, storniert_override=False, parent=None):
    """Erstellt das PDF einer gespeicherten Rechnung.  Gibt den Pfad zurück
    (oder None).  Nutzt den Schnappschuss der Rechnung, sofern vorhanden."""
    with db_connect() as conn:
        r = conn.execute("SELECT * FROM rechnungen WHERE id=?", (rid,)).fetchone()
        if r is None:
            return None
        k_live = conn.execute(
            "SELECT * FROM kunden WHERE id=?", (r["kunde_id"],)).fetchone()
        p_live = conn.execute(
            "SELECT * FROM posten WHERE rechnung_id=? ORDER BY datum,typ,id",
            (rid,)).fetchall()
        cfg = conn.execute(
            "SELECT wert FROM einstellungen WHERE schluessel='absender'").fetchone()

    snap = None
    try:
        if r["snapshot"]:
            snap = json.loads(r["snapshot"])
    except Exception:
        snap = None
    if snap:
        k, posten = snap["kunde"], snap["posten"]
        absender = snap.get("absender") or {}
        waehrung = snap.get("waehrung") or hole_waehrung()
    else:                                   # ältere Rechnungen ohne Schnappschuss
        k, posten = dict(k_live), [dict(p) for p in p_live]
        try:
            absender = json.loads(cfg["wert"]) if cfg else {}
        except Exception:
            absender = {}
        waehrung = hole_waehrung()

    ist_storniert = bool(r["storniert"]) or storniert_override
    tags, raw = _baue_tags(r, k, absender, posten, waehrung, ist_storniert)

    if not tmpl_name:
        tmpl_name = r["template"]
    if not tmpl_name or not os.path.exists(template_pfad(tmpl_name)):
        tmpl_name = template_default()

    pdf_dir = os.path.join(APP_DIR, "rechnungen_pdf")
    os.makedirs(pdf_dir, exist_ok=True)
    pdf_pfad = _eindeutiger_pfad(
        os.path.join(pdf_dir, _rechnung_dateiname(r["nummer"], k, ist_storniert)), rid)
    if not _render_template_pdf(tmpl_name, tags, raw, pdf_pfad,
                                f"Rechnung {r['nummer']}", parent):
        return None
    with db_connect() as conn:
        conn.execute("UPDATE rechnungen SET pdf_pfad=? WHERE id=?", (pdf_pfad, rid))
    return pdf_pfad


def template_vorschau(tmpl_name, parent=None, storniert=False):
    """Beispiel-PDF mit dem gewählten Template erzeugen und öffnen."""
    tags, raw = beispiel_tags(storniert)
    ordner = os.path.join(APP_DIR, "vorschau")
    os.makedirs(ordner, exist_ok=True)
    pdf = os.path.join(
        ordner, "Vorschau_" + _dateiname_teil(os.path.splitext(tmpl_name)[0]) + ".pdf")
    if _render_template_pdf(tmpl_name, tags, raw, pdf,
                            f"Vorschau {tmpl_name}", parent):
        subprocess.run(["open", pdf])


# ══════════════════════════════════════════════════════════════════════════════
# Template-Editor  (reiner Text – kein TextEdit nötig)
# ══════════════════════════════════════════════════════════════════════════════
class TemplateEditorDialog(ctk.CTkToplevel):
    def __init__(self, parent, name):
        super().__init__(parent)
        self.name = name
        self.pfad = template_pfad(name)
        self.title(f"Template bearbeiten – {name}")
        zentriere_fenster(self, 960, 740)
        self.minsize(680, 460)
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(self, text=name,
                     font=ctk.CTkFont(size=14, weight="bold")).grid(
                     row=0, column=0, sticky="w", padx=16, pady=(14, 6))

        schrift = ctk.CTkFont(family="Menlo", size=12)
        try:
            self.text = ctk.CTkTextbox(self, font=schrift, wrap="word", undo=True)
        except (TypeError, ValueError):
            self.text = ctk.CTkTextbox(self, font=schrift, wrap="word")
        self.text.grid(row=1, column=0, sticky="nsew", padx=16, pady=(0, 8))

        inhalt = ""
        try:
            with open(self.pfad, encoding="utf-8") as f:
                inhalt = f.read()
        except OSError as e:
            messagebox.showerror("Fehler",
                f"Template nicht lesbar:\n{e}", parent=self)
        self.text.insert("0.0", inhalt)
        self._gespeichert = inhalt

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 14))
        self.status = ctk.CTkLabel(bar, text="", text_color="gray",
                                   font=ctk.CTkFont(size=11))
        self.status.pack(side="left")
        ctk.CTkButton(bar, text="Schließen", **BTN_OUTLINE,
                      command=self._schliessen).pack(side="right", padx=(6, 0))
        ctk.CTkButton(bar, text="Speichern & Vorschau",
                      command=self._vorschau).pack(side="right", padx=6)
        ctk.CTkButton(bar, text="Speichern", **BTN_OUTLINE,
                      command=self._speichern).pack(side="right", padx=6)
        self.storno_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(bar, text="Vorschau mit Storno-Vermerk",
                        variable=self.storno_var).pack(side="right", padx=12)

        self.protocol("WM_DELETE_WINDOW", self._schliessen)
        for seq in ("<Command-s>", "<Control-s>"):
            try:
                self.bind(seq, lambda e: (self._speichern(), "break")[1])
            except Exception:
                pass
        self.after(150, self._fokus)

    def _fokus(self):
        try:
            self.lift()
            self.focus_force()
            self.text.focus_set()
        except Exception:
            pass

    def _inhalt(self):
        return self.text.get("0.0", "end-1c")

    def _speichern(self):
        inhalt = self._inhalt()
        try:
            with open(self.pfad, "w", encoding="utf-8") as f:
                f.write(inhalt)
        except OSError as e:
            messagebox.showerror("Fehler",
                f"Konnte nicht speichern:\n{e}", parent=self)
            return False
        self._gespeichert = inhalt
        self.status.configure(
            text="Gespeichert um " + datetime.now().strftime("%H:%M:%S"))
        return True

    def _vorschau(self):
        if self._speichern():
            template_vorschau(self.name, parent=self,
                              storniert=self.storno_var.get())

    def _schliessen(self):
        if self._inhalt() != self._gespeichert:
            antwort = messagebox.askyesnocancel(
                "Ungespeicherte Änderungen",
                f"'{self.name}' vor dem Schließen speichern?", parent=self)
            if antwort is None:
                return
            if antwort and not self._speichern():
                return
        self.destroy()


# ══════════════════════════════════════════════════════════════════════════════
# Rechnungs-Erstellen-Dialog
# ══════════════════════════════════════════════════════════════════════════════
class RechnungErstellenDialog(ctk.CTkToplevel):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.title("Neue Rechnung erstellen")
        zentriere_fenster(self, 760, 720)
        self.after(100, lambda: (self.grab_set(), self.lift(), self.focus_force()))
        self._build()

    def _build(self):
        # ── Strategie: grid statt pack, damit Buttons IMMER unten sichtbar ──
        self.grid_rowconfigure(3, weight=1)   # nur check_frame wächst
        self.grid_columnconfigure(0, weight=1)

        # Titel
        ctk.CTkLabel(self, text="Neue Rechnung erstellen",
                     font=ctk.CTkFont(size=16, weight="bold")).grid(
                     row=0, column=0, pady=(16,8), padx=20, sticky="w")

        # Kopfbereich
        kf = ctk.CTkFrame(self, fg_color=("gray90","gray20"), corner_radius=8)
        kf.grid(row=1, column=0, sticky="ew", padx=20, pady=(0,6))

        with db_connect() as conn:
            self.kunden = conn.execute(
                "SELECT id,name FROM kunden ORDER BY name").fetchall()
        namen = [k["name"] for k in self.kunden]
        self.kunden_map = {k["name"]: k["id"] for k in self.kunden}

        if not namen:
            ctk.CTkLabel(self, text="⚠ Keine Kunden vorhanden.",
                         text_color="orange").grid(row=1,column=0,pady=20)
            ctk.CTkButton(self, text="Schließen",
                          command=self.destroy).grid(row=2,column=0,pady=8)
            return

        def kopf_zeile(parent, label, widget_fn):
            r = ctk.CTkFrame(parent, fg_color="transparent")
            r.pack(fill="x", padx=12, pady=3)
            ctk.CTkLabel(r, text=label, width=130, anchor="w").pack(side="left")
            w = widget_fn(r); w.pack(side="left")
            return w

        self.kunde_var = ctk.StringVar(value=namen[0])
        kopf_zeile(kf, "Kunde:", lambda p: ctk.CTkOptionMenu(
            p, variable=self.kunde_var, values=namen,
            command=self._lade_posten, width=300))

        self.nr_entry = ctk.CTkEntry(kf, width=200)
        self.nr_entry.insert(0, naechste_rechnungsnummer())
        kopf_zeile(kf, "Rechnungs-Nr.:", lambda p: self.nr_entry)

        self.mwst_entry = ctk.CTkEntry(kf, width=80)
        self.mwst_entry.insert(0, "0")
        self.mwst_entry.bind("<KeyRelease>", lambda e: self._summe())
        kopf_zeile(kf, "MwSt. %:", lambda p: self.mwst_entry)

        tmpls = template_liste()
        self.tmpl_var = ctk.StringVar(value=tmpls[0] if tmpls else "standard.html")
        kopf_zeile(kf, "Template:", lambda p: ctk.CTkOptionMenu(
            p, variable=self.tmpl_var, values=tmpls, width=300))

        # Bemerkung (optional): erscheint auf der Rechnung vor "Bitte überweisen …"
        br_ = ctk.CTkFrame(kf, fg_color="transparent")
        br_.pack(fill="x", padx=12, pady=(3, 8))
        ctk.CTkLabel(br_, text="Bemerkung:", width=130, anchor="w").pack(
            side="left", anchor="n", pady=(4, 0))
        self.bem_box = ctk.CTkTextbox(br_, height=56)
        self.bem_box.pack(side="left", fill="x", expand=True)

        # Label-Zeile über Postenliste
        lf = ctk.CTkFrame(self, fg_color="transparent")
        lf.grid(row=2, column=0, sticky="ew", padx=20, pady=(4,2))
        ctk.CTkLabel(lf, text="Offene Posten:", anchor="w").pack(side="left")
        ctk.CTkButton(lf, text="Keine", width=52, height=26, **BTN_OUTLINE,
                      command=self._keine).pack(side="right", padx=2)
        ctk.CTkButton(lf, text="Alle",  width=52, height=26, **BTN_OUTLINE,
                      command=self._alle).pack(side="right", padx=2)

        # Summen-Label – IMMER sichtbar unter der Liste
        # Wichtig: VOR _lade_posten() erstellen, da Checkbox-Traces sofort feuern
        self.summe_lbl = ctk.CTkLabel(
            self, text="—", font=ctk.CTkFont(size=13, weight="bold"))
        self.summe_lbl.grid(row=4, column=0, pady=(4,2))

        # Button-Leiste – IMMER am unteren Rand
        bf = ctk.CTkFrame(self, fg_color="transparent")
        bf.grid(row=5, column=0, sticky="ew", padx=20, pady=(2,16))
        bf.grid_columnconfigure((0,1), weight=1)
        ctk.CTkButton(bf, text="Abbrechen", **BTN_OUTLINE,
                      command=self.destroy).grid(
                      row=0, column=0, sticky="ew", padx=(0,4))
        ctk.CTkButton(bf, text="✓  Rechnung erstellen & PDF",
                      command=self._erstellen).grid(
                      row=0, column=1, sticky="ew", padx=(4,0))

        # Scrollbarer Postenbereich – NACH den Buttons initialisieren,
        # damit summe_lbl beim ersten trace_add-Aufruf bereits existiert
        self.check_frame = ctk.CTkScrollableFrame(self)
        self.check_frame.grid(row=3, column=0, sticky="nsew",
                              padx=20, pady=(0,4))
        self.check_vars = []
        self._lade_posten()

    def _lade_posten(self, *_):
        for w in self.check_frame.winfo_children(): w.destroy()
        self.check_vars = []
        kid = self.kunden_map.get(self.kunde_var.get())
        if not kid: return
        waehrung = hole_waehrung()
        with db_connect() as conn:
            k = conn.execute(
                "SELECT stundensatz FROM kunden WHERE id=?",(kid,)).fetchone()
            rows = conn.execute(
                "SELECT id,datum,beschreibung,typ,dauer_min,betrag"
                " FROM posten WHERE kunde_id=? AND abgerechnet=0"
                " ORDER BY datum",(kid,)).fetchall()
        self.stundensatz = k["stundensatz"] if k else 0
        if not rows:
            ctk.CTkLabel(self.check_frame,
                text="Keine offenen Posten.", text_color="gray").pack(pady=20)
            self._summe(); return

        typ_icon = {"arbeit":"⏱","pauschale":"📋","auslagen":"🧾"}
        for row in rows:
            if row["typ"]=="arbeit":
                b = min_zu_h(row["dauer_min"]) * self.stundensatz
            else:
                b = row["betrag"]
            var = ctk.BooleanVar(value=True)
            var.trace_add("write", lambda *a: self._summe())
            rf = ctk.CTkFrame(self.check_frame, corner_radius=6,
                              fg_color=("gray92","gray22"))
            rf.pack(fill="x", padx=2, pady=3)
            ctk.CTkCheckBox(rf, text="", variable=var,
                            width=30).pack(side="left", padx=(8,4), pady=8)
            info = ctk.CTkFrame(rf, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True)
            icon = typ_icon.get(row["typ"],"?")
            dauer_str = (min_zu_hms(row["dauer_min"])
                         if row["typ"]=="arbeit" else "pauschal")
            ctk.CTkLabel(info,
                text=f"{icon} {row['datum']}  {dauer_str}  →  {b:.2f} {waehrung}",
                font=ctk.CTkFont(size=11), text_color="gray",
                anchor="w").pack(fill="x", padx=4, pady=(6,1))
            ctk.CTkLabel(info,
                text=row["beschreibung"][:90]+(
                    "…" if len(row["beschreibung"])>90 else ""),
                anchor="w").pack(fill="x", padx=4, pady=(0,6))
            self.check_vars.append((var, row["id"], row["typ"],
                                    row["dauer_min"], row["betrag"]))
        self._summe()

    def _alle(self):
        for var,*_ in self.check_vars: var.set(True)
    def _keine(self):
        for var,*_ in self.check_vars: var.set(False)

    def _summe(self):
        waehrung = hole_waehrung()
        netto = 0.0
        for var, _, typ, dauer_min, betrag in self.check_vars:
            if not var.get(): continue
            if typ=="arbeit": netto += min_zu_h(dauer_min)*self.stundensatz
            else: netto += betrag
        try: mwst_pct = float(self.mwst_entry.get().replace(",",".") or "0")
        except (ValueError, AttributeError): mwst_pct = 0
        brutto = netto*(1+mwst_pct/100)
        self._netto = netto
        self.summe_lbl.configure(
            text=(f"Netto: {netto:.2f} {waehrung}   |   "
                  f"MwSt {mwst_pct:g}%: {netto*mwst_pct/100:.2f}   |   "
                  f"Brutto: {brutto:.2f} {waehrung}"))

    def _erstellen(self):
        ausgewaehlt = [(aid, typ, dm, bt)
                       for var,aid,typ,dm,bt in self.check_vars if var.get()]
        if not ausgewaehlt:
            messagebox.showwarning("Hinweis",
                "Bitte mindestens einen Posten auswählen.", parent=self); return
        kid    = self.kunden_map.get(self.kunde_var.get())
        nummer = self.nr_entry.get().strip()
        if not nummer:
            messagebox.showerror("Fehler","Rechnungsnummer fehlt.",parent=self); return
        try: mwst = float(self.mwst_entry.get().replace(",",".") or "0")
        except ValueError: mwst = 0
        self._summe()
        netto = getattr(self, "_netto", 0.0)

        bemerkung = self.bem_box.get("0.0", "end-1c").strip()

        # Wechselkurs im Hintergrund holen (blockiert UI nicht)
        waehrung    = hole_waehrung()
        wk_waehrung = hole_einstellung("wechsel_waehrung", "")
        wechselkurs = None
        if wk_waehrung and wk_waehrung != waehrung:
            import threading
            ergebnis = {}
            def _holen():
                ergebnis["kurs"] = hole_wechselkurs(waehrung, wk_waehrung)
            t = threading.Thread(target=_holen, daemon=True)
            t.start()
            t.join(timeout=8)   # max. 8 Sekunden warten
            wechselkurs = ergebnis.get("kurs")   # None wenn Timeout/Fehler

        try:
            with db_connect() as conn:
                conn.execute(
                    "INSERT INTO rechnungen(nummer,kunde_id,datum,betrag_netto,"
                    "mwst_prozent,wechselkurs,wechsel_waehrung,template,bemerkung)"
                    " VALUES(?,?,?,?,?,?,?,?,?)",
                    (nummer,kid,str(date.today()),netto,mwst,
                     wechselkurs,wk_waehrung or None,self.tmpl_var.get(),
                     bemerkung or None))
                rid = conn.execute(
                    "SELECT id FROM rechnungen WHERE nummer=?",(nummer,)
                ).fetchone()["id"]
                for aid,*_ in ausgewaehlt:
                    conn.execute(
                        "UPDATE posten SET abgerechnet=1,rechnung_id=? WHERE id=?",
                        (rid,aid))
                _snapshot_speichern(conn, rid)   # Inhalt der Rechnung festhalten
        except sqlite3.IntegrityError:
            messagebox.showerror("Fehler",
                f"Rechnungsnummer '{nummer}' bereits vergeben.",parent=self); return
        except Exception as e:
            messagebox.showerror("Fehler",str(e),parent=self); return

        pdf_pfad = _pdf_aus_rechnung(rid, tmpl_name=self.tmpl_var.get(), parent=self)
        if pdf_pfad:
            messagebox.showinfo("Erstellt",
                f"Rechnung {nummer} gespeichert.\n{pdf_pfad}",parent=self)
            subprocess.run(["open", pdf_pfad])
        else:
            messagebox.showinfo("Gespeichert",
                f"Rechnung {nummer} gespeichert (kein PDF).",parent=self)
        self.app.aktualisiere_alle()
        self.destroy()


# ══════════════════════════════════════════════════════════════════════════════
# Auswertungs-Seite  (Rechnungsliste Datum X – Datum Y + Wechselkurs)
# ══════════════════════════════════════════════════════════════════════════════
class AuswertungsSeite(ctk.CTkFrame):
    def __init__(self, parent, app):
        super().__init__(parent, fg_color="transparent")
        self.app = app; self._build()

    def _build(self):
        ctk.CTkLabel(self, text="Auswertung / Rechnungsliste",
                     font=ctk.CTkFont(size=20, weight="bold")).pack(
                     pady=(16,8), padx=20, anchor="w")

        # Filterzeile
        ff = ctk.CTkFrame(self, fg_color=("gray90","gray20"), corner_radius=8)
        ff.pack(fill="x", padx=20, pady=(0,8))
        frow = ctk.CTkFrame(ff, fg_color="transparent")
        frow.pack(fill="x", padx=12, pady=10)

        ctk.CTkLabel(frow, text="Von:", anchor="w").pack(side="left")
        self.von_e = ctk.CTkEntry(frow, width=120,
                                  placeholder_text="JJJJ-MM-TT")
        self.von_e.pack(side="left", padx=(4,16))
        ctk.CTkLabel(frow, text="Bis:", anchor="w").pack(side="left")
        self.bis_e = ctk.CTkEntry(frow, width=120,
                                  placeholder_text="JJJJ-MM-TT")
        self.bis_e.pack(side="left", padx=(4,16))

        # Stornierte einschliessen?
        self.storno_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(frow, text="Stornierte einschließen",
                        variable=self.storno_var).pack(side="left", padx=12)

        ctk.CTkButton(frow, text="Anzeigen", width=110,
                      command=self.aktualisieren).pack(side="left", padx=8)
        ctk.CTkButton(frow, text="Exportieren (CSV)", width=140,
                      **BTN_OUTLINE,
                      command=self._exportieren).pack(side="left", padx=4)

        # Summenzeile
        self.summe_lbl = ctk.CTkLabel(
            self, text="", font=ctk.CTkFont(size=13, weight="bold"))
        self.summe_lbl.pack(anchor="w", padx=24, pady=(0,4))

        # Tabelle – Spalten werden dynamisch je nach Wechselkurs-Einstellung gebaut
        self.wk_waehrung = ""
        self.liste = None
        self._baue_tabelle()

    def _baue_tabelle(self, wk_waehrung=""):
        """Tabelle neu aufbauen wenn Wechselkurs-Währung sich ändert."""
        if self.liste:
            self.liste.pack_forget()
            self.liste.destroy()
        if wk_waehrung:
            cols    = ("nummer","datum","name","ort","land",
                       "betrag","kurs","betrag_wk","bezahlt","status")
            headers = ("Nr.","Datum","Empfänger","Ort","Land",
                       "Betrag","Kurs",f"Betrag {wk_waehrung}","Bezahlt","Status")
        else:
            cols    = ("nummer","datum","name","ort","land",
                       "betrag","bezahlt","status")
            headers = ("Nr.","Datum","Empfänger","Ort","Land",
                       "Betrag","Bezahlt","Status")
        gew = ((1.3, 1.1, 1.6, 1.2, 1.2, 1.2, 0.9, 1.3, 0.9, 0.8) if len(cols) == 10
               else (1.3, 1.1, 1.7, 1.2, 1.2, 1.3, 0.9, 0.8))
        self.liste = TabelleWidget(self, cols, headers, name="auswertung",
                                   gewichte=gew)
        self.liste.pack(fill="both", expand=True, padx=20, pady=8)

    def aktualisieren(self):
        waehrung     = hole_waehrung()
        wk_neu       = hole_einstellung("wechsel_waehrung", "")

        # Tabelle neu bauen falls Währung sich geändert hat
        if wk_neu != self.wk_waehrung:
            self.wk_waehrung = wk_neu
            self._baue_tabelle(wk_neu)

        von = self.von_e.get().strip() or "0000-00-00"
        bis = self.bis_e.get().strip() or "9999-99-99"

        with db_connect() as conn:
            sql = ("SELECT r.id,r.nummer,r.datum,k.name,k.ort,k.land,"
                   "r.betrag_netto,r.mwst_prozent,r.wechselkurs,"
                   "r.wechsel_waehrung,r.bezahlt,r.storniert"
                   " FROM rechnungen r JOIN kunden k ON k.id=r.kunde_id"
                   " WHERE r.datum>=? AND r.datum<=?")
            params = [von, bis]
            if not self.storno_var.get():
                sql += " AND r.storniert=0"
            sql += " ORDER BY r.datum"
            rows = conn.execute(sql, params).fetchall()

        gesamt_orig = sum(
            r["betrag_netto"] * (1 + r["mwst_prozent"] / 100) for r in rows)

        # Gesamtsumme auch in Zielwährung wenn möglich
        if self.wk_waehrung and self.wk_waehrung != waehrung:
            # Alle Zeilen mit Kurs summieren
            gesamt_wk = sum(
                r["betrag_netto"] * (1 + r["mwst_prozent"] / 100)
                * (r["wechselkurs"] or 0)
                for r in rows
                if r["wechselkurs"] and r["wechsel_waehrung"] == self.wk_waehrung)
            summe_txt = (
                f"{len(rows)} Rechnungen  |  "
                f"Brutto: {gesamt_orig:.2f} {waehrung}"
                + (f"  ≈  {gesamt_wk:.2f} {self.wk_waehrung}"
                   if gesamt_wk else ""))
        else:
            summe_txt = (f"{len(rows)} Rechnungen  |  "
                         f"Brutto: {gesamt_orig:.2f} {waehrung}")
        self.summe_lbl.configure(text=summe_txt)

        daten = []
        for r in rows:
            brutto = r["betrag_netto"] * (1 + r["mwst_prozent"] / 100)
            hat_kurs = (r["wechselkurs"]
                        and r["wechsel_waehrung"] == self.wk_waehrung)

            if self.wk_waehrung and self.wk_waehrung != waehrung:
                kurs_str = (f"{r['wechselkurs']:.4f}"
                            if hat_kurs else "—")
                betrag_wk = (f"{brutto * r['wechselkurs']:.2f} {self.wk_waehrung}"
                             if hat_kurs else "—")
                daten.append((
                    r["id"], r["nummer"], r["datum"], r["name"],
                    r["ort"] or "", r["land"] or "",
                    f"{brutto:.2f} {waehrung}",
                    kurs_str,
                    betrag_wk,
                    "✅" if r["bezahlt"] else "—",
                    "🚫" if r["storniert"] else "✓",
                ))
            else:
                daten.append((
                    r["id"], r["nummer"], r["datum"], r["name"],
                    r["ort"] or "", r["land"] or "",
                    f"{brutto:.2f} {waehrung}",
                    "✅" if r["bezahlt"] else "—",
                    "🚫" if r["storniert"] else "✓",
                ))
        self.liste.setze_daten(daten)

    def _exportieren(self):
        if not self.liste._zeilen_count:
            messagebox.showinfo("Hinweis","Keine Daten zum Exportieren."); return
        pfad = filedialog.asksaveasfilename(
            title="CSV speichern",
            defaultextension=".csv",
            filetypes=[("CSV","*.csv"),("Alle","*.*")])
        if not pfad: return
        waehrung = hole_waehrung()
        with db_connect() as conn:
            von = self.von_e.get().strip() or "0000-00-00"
            bis = self.bis_e.get().strip() or "9999-99-99"
            sql = ("SELECT r.nummer,r.datum,k.name,k.ort,k.land,"
                   "r.betrag_netto,r.mwst_prozent,r.wechselkurs,"
                   "r.wechsel_waehrung,r.bezahlt,r.storniert"
                   " FROM rechnungen r JOIN kunden k ON k.id=r.kunde_id"
                   " WHERE r.datum>=? AND r.datum<=?")
            params = [von, bis]
            if not self.storno_var.get():
                sql += " AND r.storniert=0"
            sql += " ORDER BY r.datum"
            rows = conn.execute(sql, params).fetchall()
        wk_w = self.wk_waehrung
        with open(pfad, "w", encoding="utf-8") as f:
            header = f"Nummer;Datum;Empfänger;Ort;Land;Brutto ({waehrung})"
            if wk_w:
                header += f";Kurs;Betrag ({wk_w})"
            header += ";Bezahlt;Status\n"
            f.write(header)
            for r in rows:
                brutto = r["betrag_netto"] * (1 + r["mwst_prozent"] / 100)
                hat_kurs = (wk_w and r["wechselkurs"]
                            and r["wechsel_waehrung"] == wk_w)
                zeile = (f"{r['nummer']};{r['datum']};{r['name']};"
                         f"{r['ort'] or ''};{r['land'] or ''};"
                         f"{brutto:.2f}")
                if wk_w:
                    if hat_kurs:
                        betrag_wk = brutto * r["wechselkurs"]
                        zeile += (f";{r['wechselkurs']:.4f}"
                                  f";{betrag_wk:.2f}")
                    else:
                        zeile += ";—;—"
                zeile += (f";{'Ja' if r['bezahlt'] else 'Nein'};"
                          f"{'Storniert' if r['storniert'] else 'Aktiv'}\n")
                f.write(zeile)
        messagebox.showinfo("Exportiert", f"CSV gespeichert:\n{pfad}")


# ══════════════════════════════════════════════════════════════════════════════
# Einstellungs-Seite
# ══════════════════════════════════════════════════════════════════════════════
class EinstellungsSeite(ctk.CTkFrame):
    ABSENDER_FELDER = [
        ("Ihr Name",                 "name"),
        ("Firma / Bezeichnung",      "firma"),
        ("Adresse",                  "adresse"),
        ("PLZ",                      "plz"),
        ("Ort",                      "ort"),
        ("Land",                     "land"),
        ("E-Mail",                   "email"),
        ("IBAN",                     "iban"),
        ("BIC",                      "bic"),
        ("Steuernummer / USt-IdNr.", "steuernr"),
    ]
    def __init__(self, parent, app):
        super().__init__(parent, fg_color="transparent")
        self.app = app; self._build()

    def _build(self):
        ctk.CTkLabel(self, text="Einstellungen",
                     font=ctk.CTkFont(size=20, weight="bold")).pack(
                     pady=(16,4), padx=20, anchor="w")

        sf = ctk.CTkScrollableFrame(self)
        sf.pack(fill="both", expand=True, padx=20, pady=8)

        # ── Absender ─────────────────────────────────────────────────────────
        ctk.CTkLabel(sf, text="Absenderdaten",
                     font=ctk.CTkFont(size=14,weight="bold")).pack(
                     padx=4, anchor="w", pady=(0,4))
        self.entries = {}
        for label, key in self.ABSENDER_FELDER:
            ctk.CTkLabel(sf, text=label, anchor="w").pack(
                fill="x", padx=4, pady=(8,1))
            e = ctk.CTkEntry(sf)
            e.pack(fill="x", padx=4)
            self.entries[key] = e
        ctk.CTkButton(sf, text="Absenderdaten speichern",
                      command=self._speichern_absender).pack(
                      pady=(12,4), fill="x", padx=4)

        # ── Währung ───────────────────────────────────────────────────────────
        ctk.CTkLabel(sf, text="Währung & Wechselkurs",
                     font=ctk.CTkFont(size=14,weight="bold")).pack(
                     pady=(20,4), padx=4, anchor="w")
        wrow = ctk.CTkFrame(sf, fg_color="transparent")
        wrow.pack(fill="x", padx=4, pady=4)
        ctk.CTkLabel(wrow, text="Hauptwährung (ISO-Kürzel):",
                     anchor="w", width=220).pack(side="left")
        self.waehrung_e = ctk.CTkEntry(wrow, width=80,
                                       placeholder_text="EUR")
        self.waehrung_e.pack(side="left", padx=8)

        wkrow = ctk.CTkFrame(sf, fg_color="transparent")
        wkrow.pack(fill="x", padx=4, pady=4)
        ctk.CTkLabel(wkrow, text="Wechselkurs-Zielwährung (Auswertung):",
                     anchor="w", width=260).pack(side="left")
        self.wk_waehrung_e = ctk.CTkEntry(wkrow, width=80,
                                           placeholder_text="CHF")
        self.wk_waehrung_e.pack(side="left", padx=8)

        ctk.CTkLabel(sf,
            text="Die Zielwährung wird bei jeder Rechnungsstellung automatisch\n"
                 "als Tageskurs abgerufen (benötigt Internet) und in der Auswertung angezeigt.",
            text_color="gray", font=ctk.CTkFont(size=11),
            justify="left").pack(fill="x", padx=4, pady=(2,4))
        ctk.CTkButton(sf, text="Währungseinstellungen speichern",
                      command=self._speichern_waehrung).pack(
                      pady=(4,4), fill="x", padx=4)

        # ── Manuelle Wechselkurs-CSV ──────────────────────────────────────────
        ctk.CTkLabel(sf, text="Manuelle Wechselkurse (Fallback)",
                     font=ctk.CTkFont(size=12, weight="bold")).pack(
                     pady=(14,2), padx=4, anchor="w")
        ctk.CTkLabel(sf,
            text="Falls die automatischen APIs nicht funktionieren: "
                 "CSV-Datei wechselkurse.csv im Programmordner ablegen.\n"
                 "Format pro Zeile:  DATUM,VON,ZU,KURS\n"
                 "Beispiel:  2025-06-01,EUR,CHF,0.9312\n"
                 "Der neueste Eintrag pro Währungspaar wird verwendet.",
            text_color="gray", font=ctk.CTkFont(size=11),
            justify="left", wraplength=520).pack(
            fill="x", padx=4, pady=(0,4))

        csv_bf = ctk.CTkFrame(sf, fg_color="transparent")
        csv_bf.pack(fill="x", padx=4, pady=(0,4))
        ctk.CTkButton(csv_bf, text="CSV öffnen / erstellen",
                      **BTN_OUTLINE,
                      command=self._csv_oeffnen).pack(side="left", padx=(0,8))
        ctk.CTkButton(csv_bf, text="Log anzeigen",
                      **BTN_OUTLINE,
                      command=self._log_anzeigen).pack(side="left")

        ctk.CTkLabel(sf,
            text="Test-Skript: Im Terminal ausführen:\n"
                 "python3 wechselkurs_test.py EUR CHF",
            text_color="gray", font=ctk.CTkFont(size=11),
            justify="left").pack(fill="x", padx=4, pady=(0,8))

        # ── Templates ─────────────────────────────────────────────────────────
        ctk.CTkLabel(sf, text="Rechnungs-Templates",
                     font=ctk.CTkFont(size=14,weight="bold")).pack(
                     pady=(20,4), padx=4, anchor="w")
        ctk.CTkLabel(sf,
            text="Das Template bestimmt das Aussehen der PDF-Rechnung. "
                 "„standard.html“ wird verwendet, wenn bei der Rechnungsstellung "
                 "kein anderes Template gewählt wird. Mit „Vorschau“ siehst du "
                 "das Ergebnis sofort mit Beispieldaten.",
            text_color="gray", font=ctk.CTkFont(size=11),
            justify="left", wraplength=560).pack(fill="x", padx=4, pady=(0,6))

        tbf = ctk.CTkFrame(sf, fg_color="transparent")
        tbf.pack(fill="x", padx=4, pady=4)
        ctk.CTkButton(tbf, text="+ Neues Template",
                      command=self._template_neu).pack(side="left", padx=(0,8))
        ctk.CTkButton(tbf, text="Standard wiederherstellen", **BTN_OUTLINE,
                      command=self._template_reset).pack(side="left", padx=(0,8))
        ctk.CTkButton(tbf, text="Ordner im Finder zeigen", **BTN_OUTLINE,
                      command=self._template_ordner).pack(side="left")

        self.tmpl_liste_frame = ctk.CTkFrame(sf, fg_color="transparent")
        self.tmpl_liste_frame.pack(fill="x", padx=4, pady=(4,4))

        ctk.CTkLabel(sf,
            text="Platzhalter:  {{rechnung_nummer}} {{rechnung_datum}} {{waehrung}} {{gesamt_stunden}}\n"
                 "{{leistungen}} {{auslagen}} (fertige Tabellenzeilen)   {{leistungen_netto}} {{auslagen_summe}}\n"
                 "{{gesamt_netto}} {{mwst_prozent}} {{mwst_betrag}} {{gesamt_brutto}} {{bemerkung}} {{rechnung_laufnummer}} {{qr_code}}\n"
                 "{{kunde_name}} {{kunde_firma}} {{kunde_adresse}} {{kunde_plz}} {{kunde_ort}} "
                 "{{kunde_land}} {{kunde_email}} {{kunde_stundensatz}}\n"
                 "{{absender_name}} {{absender_firma}} {{absender_adresse}} {{absender_plz}} "
                 "{{absender_ort}} {{absender_land}} {{absender_email}} {{absender_iban}} "
                 "{{absender_bic}} {{absender_steuernr}}\n"
                 "Bedingte Teile:  {{#hat_auslagen}} … {{/hat_auslagen}}   {{#hat_leistungen}} …   {{#hat_bemerkung}} …   {{#hat_qr}} …   {{#storniert}} … {{/storniert}}\n"
                 "Unterstütztes HTML/CSS und weitere Tipps: siehe LIES_MICH.md, Abschnitt „Templates“.",
            text_color="gray", font=ctk.CTkFont(size=11),
            justify="left", wraplength=560).pack(fill="x", padx=4, pady=(4,8))

        # ── Backup ────────────────────────────────────────────────────────────
        ctk.CTkLabel(sf, text="Datensicherung",
                     font=ctk.CTkFont(size=14,weight="bold")).pack(
                     pady=(4,4), padx=4, anchor="w")
        self.backup_status_lbl = ctk.CTkLabel(sf, text="",
            text_color="gray", font=ctk.CTkFont(size=11), anchor="w")
        self.backup_status_lbl.pack(fill="x", padx=4, pady=(0,6))
        bb = ctk.CTkFrame(sf, fg_color="transparent")
        bb.pack(fill="x", padx=4, pady=(0,8))
        ctk.CTkButton(bb, text="Jetzt sichern",
                      command=self._backup_jetzt).pack(side="left", padx=(0,8))
        ctk.CTkButton(bb, text="Backup einspielen…",
                      **BTN_OUTLINE,
                      command=self._backup_einspielen).pack(side="left", padx=(0,8))
        ctk.CTkButton(bb, text="Backup-Ordner öffnen",
                      **BTN_OUTLINE,
                      command=self._backup_ordner).pack(side="left")
        ctk.CTkLabel(sf, text="Vorhandene Backups:",
                     anchor="w", font=ctk.CTkFont(size=11),
                     text_color="gray").pack(fill="x", padx=4, pady=(8,2))
        self.backup_liste_frame = ctk.CTkFrame(sf, fg_color="transparent")
        self.backup_liste_frame.pack(fill="x", padx=4, pady=(0,16))

    def aktualisieren(self):
        # Absender laden
        cfg = hole_einstellung("absender", "{}")
        try: d = json.loads(cfg)
        except Exception: d = {}
        for key, entry in self.entries.items():
            entry.delete(0,"end")
            entry.insert(0, d.get(key,""))
        # Währung
        self.waehrung_e.delete(0,"end")
        self.waehrung_e.insert(0, hole_einstellung("waehrung","EUR"))
        self.wk_waehrung_e.delete(0,"end")
        self.wk_waehrung_e.insert(0, hole_einstellung("wechsel_waehrung",""))
        # Templates
        self._aktualisiere_tmpl_liste()
        # Backup
        self.aktualisiere_backup_info()

    def _aktualisiere_tmpl_liste(self):
        for w in self.tmpl_liste_frame.winfo_children(): w.destroy()
        for name in template_liste():
            zf = ctk.CTkFrame(self.tmpl_liste_frame,
                              fg_color=("gray90","gray20"), corner_radius=6)
            zf.pack(fill="x", pady=2)
            ist_default = (name == "standard.html")
            lbl = f"⭐ {name}   (Standard)" if ist_default else name
            ctk.CTkLabel(zf, text=lbl, anchor="w",
                         font=ctk.CTkFont(size=11)).pack(
                         side="left", padx=10, pady=5, expand=True, fill="x")
            if not ist_default:
                ctk.CTkButton(zf, text="Löschen", width=70, height=26,
                              **BTN_OUTLINE,
                              command=lambda n=name: self._template_loeschen(n)
                              ).pack(side="right", padx=(2,6), pady=4)
            ctk.CTkButton(zf, text="Vorschau", width=78, height=26,
                          **BTN_OUTLINE,
                          command=lambda n=name: self._template_vorschau(n)
                          ).pack(side="right", padx=2, pady=4)
            ctk.CTkButton(zf, text="Bearbeiten", width=88, height=26,
                          **BTN_OUTLINE,
                          command=lambda n=name: self._template_bearbeiten(n)
                          ).pack(side="right", padx=2, pady=4)

    def _speichern_absender(self):
        d = {key: e.get().strip() for key, e in self.entries.items()}
        setze_einstellung("absender", json.dumps(d))
        messagebox.showinfo("Gespeichert","Absenderdaten gespeichert.")

    def _speichern_waehrung(self):
        w = self.waehrung_e.get().strip().upper() or "EUR"
        wk = self.wk_waehrung_e.get().strip().upper()
        setze_einstellung("waehrung", w)
        setze_einstellung("wechsel_waehrung", wk)
        messagebox.showinfo("Gespeichert",
            f"Hauptwährung: {w}\nWechselkurs-Zielwährung: {wk or '(keine)'}")
        self.app.aktualisiere_alle()

    def _template_neu(self):
        dialog = ctk.CTkInputDialog(
            text="Name des neuen Templates (z. B. 'mit_logo'):",
            title="Neues Template")
        name = (dialog.get_input() or "").strip()
        if not name: return
        name = re.sub(r"[^\w.\- ]+", "_", name)
        if not name.lower().endswith(".html"): name += ".html"
        pfad = template_pfad(name)
        if os.path.exists(pfad):
            messagebox.showinfo("Hinweis",
                f"Template '{name}' existiert bereits."); return
        # Standard kopieren als Basis
        std = template_pfad("standard.html")
        if not os.path.exists(std): _erstelle_standard_template()
        shutil.copy(std, pfad)
        self._aktualisiere_tmpl_liste()
        self._template_bearbeiten(name)

    def _template_bearbeiten(self, name):
        TemplateEditorDialog(self.winfo_toplevel(), name)

    def _template_vorschau(self, name):
        template_vorschau(name, parent=self.winfo_toplevel())

    def _template_ordner(self):
        os.makedirs(TMPL_DIR, exist_ok=True)
        subprocess.run(["open", TMPL_DIR])

    def _template_loeschen(self, name):
        if messagebox.askyesno("Löschen",f"Template '{name}' löschen?"):
            try: os.remove(template_pfad(name))
            except OSError: pass
            self._aktualisiere_tmpl_liste()

    def _template_reset(self):
        if messagebox.askyesno("Zurücksetzen",
                "standard.html auf das mitgelieferte Standard-Layout "
                "zurücksetzen?\n\nDie bisherige Datei wird vorher als "
                "Sicherung (.bak) im Template-Ordner abgelegt."):
            _erstelle_standard_template(sichern=True)
            self._aktualisiere_tmpl_liste()
            messagebox.showinfo("Erledigt","Standard-Template wiederhergestellt.")

    def aktualisiere_backup_info(self):
        letztes = backup_letztes_datum()
        if letztes:
            alter = (date.today()-letztes).days
            naechstes = max(0, BACKUP_TAGE-alter)
            self.backup_status_lbl.configure(
                text=(f"Letztes Backup: {letztes.strftime('%d.%m.%Y')}  "
                      f"(vor {alter} Tag{'en' if alter!=1 else ''})  –  "
                      f"nächstes automatisch in {naechstes} "
                      f"Tag{'en' if naechstes!=1 else ''}"))
        else:
            self.backup_status_lbl.configure(text="Noch kein Backup vorhanden.")
        for w in self.backup_liste_frame.winfo_children(): w.destroy()
        alle = backup_liste()
        if not alle:
            ctk.CTkLabel(self.backup_liste_frame, text="— keine —",
                         text_color="gray",
                         font=ctk.CTkFont(size=11)).pack(anchor="w",padx=4)
            return
        for name in alle[:BACKUP_MAX]:
            zf = ctk.CTkFrame(self.backup_liste_frame,
                              fg_color=("gray90","gray20"), corner_radius=6)
            zf.pack(fill="x", pady=2)
            m = re.search(r"(\d{4}-\d{2}-\d{2})_(\d{2}-\d{2}-\d{2})",name)
            anzeige = name
            if m: anzeige = f"{m.group(1)}  {m.group(2).replace('-',':')} Uhr"
            groesse = os.path.getsize(os.path.join(BACKUP_DIR,name))//1024
            ctk.CTkLabel(zf,
                text=f"📦  {anzeige}   ({groesse} KB)",
                font=ctk.CTkFont(size=11), anchor="w").pack(
                side="left", padx=10, pady=5, expand=True, fill="x")
            pfad = os.path.join(BACKUP_DIR, name)
            ctk.CTkButton(zf, text="Einspielen", width=90, height=26,
                          **BTN_OUTLINE,
                          command=lambda p=pfad: self._backup_einspielen(p)
                          ).pack(side="right", padx=6, pady=4)

    def _csv_oeffnen(self):
        csv_pfad = os.path.join(APP_DIR, "wechselkurse.csv")
        if not os.path.exists(csv_pfad):
            with open(csv_pfad, "w", encoding="utf-8") as f:
                f.write("# Manuelle Wechselkurse\n")
                f.write("# Format: DATUM,VON,ZU,KURS\n")
                f.write("# Beispiel:\n")
                f.write(f"# {date.today()},EUR,CHF,0.9312\n")
        subprocess.run(["open", "-e", csv_pfad])

    def _log_anzeigen(self):
        log_pfad = os.path.join(APP_DIR, "wechselkurs_log.txt")
        if not os.path.exists(log_pfad):
            messagebox.showinfo("Log", "Noch kein Log vorhanden.\n"
                "Das Log wird beim ersten Wechselkurs-Abruf erstellt.")
            return
        with open(log_pfad, encoding="utf-8") as f:
            inhalt = f.read().strip()
        if not inhalt:
            messagebox.showinfo("Log", "Log ist leer.")
            return
        # Letzten 30 Zeilen anzeigen
        zeilen = inhalt.split("\n")
        anzeige = "\n".join(zeilen[-30:])
        # Eigenes Fenster
        win = ctk.CTkToplevel(self)
        win.title("Wechselkurs-Log")
        zentriere_fenster(win, 600, 400)
        win.grab_set()
        tb = ctk.CTkTextbox(win, font=ctk.CTkFont(family="Courier", size=11))
        tb.pack(fill="both", expand=True, padx=16, pady=16)
        tb.insert("0.0", anzeige)
        tb.configure(state="disabled")
        ctk.CTkButton(win, text="Schließen",
                      command=win.destroy).pack(pady=(0,12))

    def _backup_jetzt(self):
        pfad = backup_erstellen(still=False)
        if pfad: self.aktualisiere_backup_info()

    def _backup_einspielen(self, pfad=None):
        if pfad is None:
            pfad = filedialog.askopenfilename(
                title="Backup auswählen",
                initialdir=BACKUP_DIR if os.path.exists(BACKUP_DIR) else APP_DIR,
                filetypes=[("SQLite Datenbank","*.db"),("Alle","*.*")])
        if not pfad: return
        if not messagebox.askyesno("Backup einspielen",
                f"Backup einspielen?\n{os.path.basename(pfad)}\n\n"
                "Der aktuelle Stand wird vorher gesichert.\n"
                "Die App startet danach neu."): return
        if backup_einspielen(pfad):
            messagebox.showinfo("Erledigt","Backup eingespielt. App startet neu.")
            import sys
            os.execv(sys.executable, [sys.executable]+sys.argv)

    def _backup_ordner(self):
        os.makedirs(BACKUP_DIR, exist_ok=True)
        subprocess.run(["open", BACKUP_DIR])


# ══════════════════════════════════════════════════════════════════════════════
# Start
# ══════════════════════════════════════════════════════════════════════════════
if __name__ == "__main__":
    if not template_liste():
        _erstelle_standard_template()
    App().mainloop()
