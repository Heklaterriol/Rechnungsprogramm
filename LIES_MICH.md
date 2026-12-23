# Rechnungsprogramm – Anleitung (v4)

Kunden mit Stundensatz, Arbeiten / Pauschalen / Auslagen erfassen, daraus
Rechnungen als PDF erzeugen, Auswertung mit Wechselkurs, automatische Backups.
Läuft auf macOS (Apple Silicon) mit Python 3 – **ohne Xcode, ohne Homebrew**.

## Dateien

| Datei | Zweck |
|---|---|
| `rechnungsprogramm.py` | das Programm |
| `html_pdf.py` | erzeugt aus den HTML-Templates die PDFs (**muss im selben Ordner liegen**) |
| `setup_und_start.sh` | Erstinstallation der Pakete und Start |
| `start.command` | Start per Doppelklick (einmalig `chmod +x start.command`) |
| `build_app.sh`, `setup_app.py` | baut eine echte `Rechnungsprogramm.app` (py2app) |
| `wechselkurs_test.py` | testet die Wechselkurs-Abfrage im Terminal |

## Installation und Start

```bash
cd ~/Downloads/Abrechnung          # Ordner mit den Dateien
bash setup_und_start.sh            # installiert customtkinter + reportlab, startet die App
```

Danach genügt `python3 rechnungsprogramm.py` oder ein Doppelklick auf `start.command`.

### Als richtige macOS-App (ohne Terminal)

```bash
bash build_app.sh                          # erzeugt dist/Rechnungsprogramm.app
cp -r dist/Rechnungsprogramm.app /Applications/
```

Beim ersten Start: Rechtsklick auf die App → „Öffnen“ (einmalig, App ist nicht signiert).
**Nach jedem Programm-Update `bash build_app.sh` erneut ausführen** und die neue App
in „Programme“ kopieren – die `.app` enthält eine Kopie des Programms.

### Wo liegen die Daten?

`~/Library/Application Support/Rechnungsprogramm/` – gilt für Skript **und** App:

| Ordner / Datei | Inhalt |
|---|---|
| `daten.db` | alle Kunden, Posten, Rechnungen, Einstellungen |
| `templates/` | Rechnungs-Templates (`.html`) und Logos |
| `rechnungen_pdf/` | erzeugte Rechnungs-PDFs, z. B. `017-Max Muster.pdf` |
| `vorschau/` | Vorschau-PDFs der Templates |
| `backups/` | automatische Sicherungen |
| `wechselkurse.csv`, `wechselkurs_log.txt` | manuelle Kurse / Protokoll der Abrufe |

## Ablauf

1. **Einstellungen:** Absenderdaten (Name, Adresse, IBAN …), Hauptwährung (z. B. `EUR`, `CHF`)
   und optional eine Zielwährung für die Auswertung.
2. **Kunden:** Name, Adresse, Land, Stundensatz.
3. **Posten:** `+ Arbeit` (Datum, Beschreibung, Minuten), `+ Pauschale` (fester Betrag,
   erscheint als „pauschal“) und `+ Auslagen` (eigene Liste unter den Leistungen).
4. **Rechnungen → + Neue Rechnung:** Kunde, Nummer, MwSt., Template wählen, optional eine
   **Bemerkung** (erscheint auf der Rechnung vor „Bitte überweisen Sie …“), Posten per
   Checkbox auswählen → *Rechnung erstellen & PDF*. Die Posten gelten danach als abgerechnet.
   Werden nur Auslagen abgerechnet, entfällt die Tabelle mit den Leistungen.
5. **Rechnungen:** PDF öffnen, als bezahlt markieren, stornieren (Posten werden wieder offen;
   das Storno-PDF mit Vermerk lässt sich jederzeit erneut erzeugen: erneut auf *Stornieren*
   klicken).
6. **Auswertung:** Rechnungen von … bis …, mit Betrag und – bei gesetzter Zielwährung –
   Tageskurs und Betrag in der Zielwährung; Export als CSV.

Beim Erstellen wird der Inhalt jeder Rechnung (Kundendaten, Posten, Währung) festgehalten.
Spätere Änderungen an Kunde oder Posten verändern bereits erstellte Rechnungen nicht.

### Dateinamen der Rechnungen

Die PDFs heißen `<Laufnummer>-<Kundenname>.pdf`, z. B. `017-Max Muster.pdf`.

* **Laufnummer** = letzte Zahl der Rechnungsnummer, mindestens 3-stellig
  (`RE-2026-0017` → `017`, `5` → `005`, `1234` → `1234`).
* **Kundenname** = Feld „Name“ des Kunden (leer: Firma), höchstens 30 Zeichen;
  Zeichen, die in Dateinamen nicht erlaubt sind (`/ \ : * ? " < > |`), entfallen.
* Storno-Exporte enden auf `_STORNO`. Würden zwei Rechnungen denselben Namen bekommen,
  wird `(2)` angehängt – es wird nie eine fremde Rechnung überschrieben.
* Schon vorhandene PDFs behalten ihren Namen.

### QR-Code zum Bezahlen

Auf Rechnungen in **Euro** steht ein QR-Code (EPC-QR, auch „GiroCode“ genannt), den die
Banking-Apps im SEPA-Raum direkt als Überweisung öffnen:

| Inhalt | Quelle |
|---|---|
| Begünstigter | „Ihr Name“ aus den Einstellungen (leer: Firma) |
| IBAN | IBAN aus den Einstellungen |
| Betrag | Gesamtbetrag der Rechnung (brutto) |
| Verwendungszweck | die Rechnungsnummer wie auf der Rechnung, z. B. „RE-2026-0049“ |

Es gibt **keinen** Code bei einer anderen Währung als Euro (der Standard kennt nur Euro),
bei stornierten Rechnungen und wenn die IBAN fehlt oder ungültig ist – dann wird die Rechnung
trotzdem erstellt und das Programm weist auf die IBAN hin.

## Listen (Kunden, Posten, Übersicht, Rechnungen, Auswertung)

* **Spaltenbreite ändern:** In der Titelzeile den Rand zwischen zwei Spalten mit der Maus ziehen
  (wie in Excel). Wird eine Spalte breiter, nimmt sie zuerst freien Platz und dann Platz von den
  Spalten rechts daneben – die Liste wird nie breiter als das Fenster.
* **Zurücksetzen:** Doppelklick auf einen Spaltenrand stellt die Standardbreiten der Liste wieder her.
* Die Breiten werden **je Liste gespeichert** und wachsen bzw. schrumpfen mit dem Fenster mit.
* Zu langer Text in einer Zelle wird abgeschnitten – Spalte breiter ziehen, um alles zu sehen.

## Templates

**Einstellungen → Rechnungs-Templates.** Dort gibt es für jedes Template
*Bearbeiten* (eingebauter Texteditor), *Vorschau* (PDF mit Beispieldaten, sofort) und *Löschen*.

* `standard.html` ist das Standard-Template; andere wählst du bei der Rechnungsstellung.
* *+ Neues Template* kopiert das Standard-Template als Ausgangspunkt.
* *Standard wiederherstellen* setzt `standard.html` auf das mitgelieferte Layout zurück
  (die bisherige Datei wird als `standard_vorher_….bak` im Template-Ordner gesichert).
* Das Template einer Rechnung wird gemerkt und bei erneutem Export wieder verwendet.
* Enthält ein Template einen Fehler, wird die Rechnung mit dem eingebauten
  Standard-Layout erstellt und du bekommst einen Hinweis. Unbekannte Platzhalter
  (Tippfehler) werden ebenfalls gemeldet.

### Platzhalter

Platzhalter stehen in doppelten geschweiften Klammern, z. B. `{{kunde_name}}`.

| Gruppe | Platzhalter |
|---|---|
| Rechnung | `rechnung_nummer` `rechnung_datum` `waehrung` `gesamt_stunden` `gesamt_netto` `mwst_prozent` `mwst_betrag` `gesamt_brutto` `leistungen_netto` `auslagen_summe` `bemerkung` `rechnung_laufnummer` `qr_code` (fertiges Bild, 3 cm; `qr_pfad` = nur der Dateipfad für eigene Größen) |
| Tabellenzeilen | `leistungen` (Datum, Beschreibung, Dauer, Satz, Betrag), `auslagen` (Datum, Beschreibung, Betrag) – gehören in ein `<tbody>` |
| Kunde | `kunde_name` `kunde_firma` `kunde_adresse` `kunde_plz` `kunde_ort` `kunde_land` `kunde_email` `kunde_stundensatz` |
| Absender | `absender_name` `absender_firma` `absender_adresse` `absender_plz` `absender_ort` `absender_land` `absender_email` `absender_iban` `absender_bic` `absender_steuernr` |

Bedingte Teile: ein Block steht zwischen `{{#name}}` und `{{/name}}` und erscheint nur, wenn die
Bedingung zutrifft:

| Bedingung | trifft zu, wenn … |
|---|---|
| `hat_auslagen` | Auslagen abgerechnet werden |
| `hat_leistungen` | Arbeiten oder Pauschalen abgerechnet werden |
| `hat_bemerkung` | eine Bemerkung eingegeben wurde |
| `hat_qr` | ein QR-Code erzeugt werden konnte (nur Euro, gültige IBAN, nicht storniert) |
| `storniert` | die Rechnung storniert ist (Storno-Banner) |

Mit `{{^hat_auslagen}} … {{/hat_auslagen}}` erscheint ein Block nur *ohne* Auslagen.

**Eigene Templates ohne diese Bausteine** funktionieren trotzdem: Gibt es keine Leistungen, wird
die Tabelle mit `{{leistungen}}` samt Überschrift und den Zeilen „Gesamtzeit“ / „Leistungen netto“
automatisch weggelassen. Eine Bemerkung wird automatisch vor dem Absatz „Bitte überweisen …“
eingefügt. Wer die Stelle selbst bestimmen will, setzt `{{bemerkung}}` (am besten innerhalb von
`{{#hat_bemerkung}} … {{/hat_bemerkung}}`) – dann greift die Automatik nicht.
Der QR-Code wird ebenso automatisch rechtsbündig hinter den Bankdaten eingefügt, wenn das
Template weder `{{qr_code}}` noch `{{#hat_qr}}` enthält.

### Unterstütztes HTML/CSS

`html_pdf.py` ist ein eigener, kleiner Renderer (kein Browser). Er kann, was man für
Rechnungen braucht – alles andere wird **ignoriert, ohne Fehler**:

* **Elemente:** `div p h1–h6 span b strong i em u s small sub sup br hr a font center ul ol li`
  `table thead tbody tr th td` (mit `colspan`), `img`, `footer`
* **Eigenschaften:** `font-family` (Helvetica/Arial/sans-serif, Times/Georgia/serif,
  Courier/Menlo/monospace), `font-size` `font-weight` `font-style` `color` `text-align`
  `line-height` `text-decoration` `text-transform` `background(-color)`
  `border` / `border-top|right|bottom|left` `margin` `padding` `width` (auch `%`)
  `vertical-align` `float: left|right` `display: none` `page-break-before|after`
* **Selektoren:** Tag, `.klasse`, `#id`, Kombinationen und Nachfahren (`table.pos td`), Gruppen (`h1, h2`)
* **Seite:** `@page { size: A4; margin: oben rechts unten links; }`
* **Einheiten:** `pt px mm cm in em %`
* **Nicht unterstützt:** Flexbox/Grid, `position`, Webfonts, Pseudo-Klassen (`:nth-child` …),
  Hintergrundbilder, SVG, `rowspan`.
* **Zeichen:** Es gibt nur die PDF-Standardschriften. Emoji, Haken (✓) u. Ä. werden weggelassen,
  nicht darstellbare Buchstaben (z. B. č, ł) durch ähnliche ASCII-Zeichen ersetzt.

Praktisches:

* `<footer> … </footer>` steht auf **jeder Seite ganz unten** (ein normales `<div>` fließt
  dagegen mit dem Inhalt mit).
* **Logo:** PNG/JPG in den Template-Ordner legen (Button *Ordner im Finder zeigen*) und
  `<img src="logo.png" width="4cm" style="float:right">` einfügen.
* Farben, Schriftgrößen und Abstände stehen im `<style>`-Block am Anfang des Templates.
* Lange Tabellen laufen über mehrere Seiten; die Kopfzeile (`<thead>`) wiederholt sich.

## Wechselkurs

Bei jeder Rechnung wird – wenn in den Einstellungen eine Zielwährung steht – der Tageskurs
abgerufen und bei der Rechnung gespeichert (Quellen der Reihe nach: eigene `wechselkurse.csv`,
EZB, frankfurter.app, open.er-api.com). Test im Terminal: `python3 wechselkurs_test.py EUR CHF`.

Manuelle Kurse: `wechselkurse.csv` (Einstellungen → *CSV öffnen / erstellen*), eine Zeile je Kurs:
`2026-06-01,EUR,CHF,0.9312` – der neueste Eintrag je Währungspaar gilt.

Meldet der Test ein SSL-/Zertifikatsproblem: `open "/Applications/Python 3.13/Install Certificates.command"`.

## Backup

Beim Start prüft das Programm, ob das letzte Backup älter als 7 Tage ist, und legt dann
selbständig eine Sicherung in `backups/` an (die letzten 10 bleiben erhalten).
Einstellungen → *Datensicherung*: sofort sichern, ein Backup einspielen (der aktuelle Stand
wird vorher gesichert) oder den Backup-Ordner öffnen.

## Fehlersuche

| Problem | Lösung |
|---|---|
| Meldung „html_pdf.py fehlt“ | `html_pdf.py` in denselben Ordner wie `rechnungsprogramm.py` legen (bei der `.app`: neu bauen) |
| Änderungen am Programm zeigen keine Wirkung | Du startest noch die alte `.app` → `bash build_app.sh` |
| Template-Änderung wirkt nicht | *Speichern* im Editor nicht vergessen; mit *Vorschau* prüfen |
| `pip3`-Fehler beim Installieren | `pip3 install customtkinter reportlab --break-system-packages` |
| App startet nicht (Sicherheitswarnung) | Rechtsklick → Öffnen, bzw. Systemeinstellungen → Datenschutz & Sicherheit → „Trotzdem öffnen“ |
