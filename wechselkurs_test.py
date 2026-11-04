#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Wechselkurs-Test – im Terminal ausführen:
    python3 wechselkurs_test.py EUR CHF
"""
import sys, urllib.request, urllib.error, json, ssl, socket

VON = sys.argv[1].upper() if len(sys.argv) > 1 else "EUR"
ZU  = sys.argv[2].upper() if len(sys.argv) > 2 else "CHF"

print(f"\nTeste Wechselkurs {VON} → {ZU}\n{'─'*40}")

# 1. Netzwerk-Grundtest
print("1) Netzwerk-Grundtest (google.com Port 443)...")
try:
    socket.setdefaulttimeout(4)
    socket.socket(socket.AF_INET, socket.SOCK_STREAM).connect(("google.com", 443))
    print("   ✅ Internet erreichbar\n")
except Exception as e:
    print(f"   ❌ Kein Internet: {e}\n")
    sys.exit(1)

# 2. SSL-Zertifikate prüfen
print("2) SSL-Zertifikate...")
try:
    ctx = ssl.create_default_context()
    with socket.create_connection(("api.frankfurter.app", 443), timeout=4) as sock:
        with ctx.wrap_socket(sock, server_hostname="api.frankfurter.app"):
            print("   ✅ SSL-Zertifikate funktionieren\n")
    ssl_ok = True
except Exception as e:
    print(f"   ⚠️  SSL-Fehler: {e}")
    print("   → Fix: open \"/Applications/Python 3.13/Install Certificates.command\"")
    print("   → App verwendet automatisch SSL-Bypass als Fallback\n")
    ssl_ok = False

def fetch(url):
    headers = {"User-Agent": "RechnungsProgramm/3"}
    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.read(), None
    except Exception as e1:
        if "CERTIFICATE" in str(e1).upper() or "SSL" in str(e1).upper():
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=8, context=ctx) as r:
                    return r.read(), "SSL-Bypass"
            except Exception as e2:
                return None, str(e2)
        return None, str(e1)

apis = [
    ("EZB-XML (frankfurter.app)",
     f"https://api.frankfurter.app/latest?from={VON}&to={ZU}",
     lambda d: json.loads(d).get("rates", {}).get(ZU)),
    ("open.er-api.com",
     f"https://open.er-api.com/v6/latest/{VON}",
     lambda d: json.loads(d).get("rates", {}).get(ZU)),
    ("exchangerate-api.com",
     f"https://api.exchangerate-api.com/v4/latest/{VON}",
     lambda d: json.loads(d).get("rates", {}).get(ZU)),
]

ok = False
for name, url, extractor in apis:
    print(f"3) Teste {name}")
    print(f"   URL: {url}")
    data, info = fetch(url)
    if data is None:
        print(f"   ❌ Fehler: {info}\n")
        continue
    try:
        kurs = extractor(data)
        hinweis = f" (via {info})" if info else ""
        if kurs:
            print(f"   ✅ 1 {VON} = {float(kurs):.4f} {ZU}{hinweis}\n")
            ok = True
        else:
            print(f"   ⚠️  Kein Kurs für {ZU} in Antwort\n")
    except Exception as e:
        print(f"   ❌ Parse-Fehler: {e}\n")

print("─"*40)
if ok:
    print("✅ Wechselkurs-Abruf funktioniert – die App sollte Kurse abrufen können.")
else:
    print("❌ Kein automatischer Kurs verfügbar.")
    print("\nAlternative: CSV-Datei wechselkurse.csv anlegen:")
    print("Format pro Zeile: DATUM,VON,ZU,KURS")
    print(f"Beispiel: 2025-06-01,{VON},{ZU},0.9312")
