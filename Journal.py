import os
import sys
import re
import sqlite3
import zlib
import json
import asyncio
import time
import threading
import subprocess  # Nécessaire pour lancer la carte sans bloquer
from datetime import datetime, timedelta

# --- Importations Conditionnelles ---

# 1. Géolocalisation Windows
try:
    import winrt.windows.devices.geolocation as geolocation
except ImportError:
    geolocation = None

# 2. Interface Saisie (Prompt Toolkit)
# Mise à jour pour gérer les touches (bloquer flèche haut)
try:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.completion import WordCompleter
    from prompt_toolkit.key_binding import KeyBindings
except ImportError:
    PromptSession = None
    KeyBindings = None

# -------------------------
# Configuration & Chemins
# -------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "journal-data")

if not os.path.exists(DATA_DIR):
    os.makedirs(DATA_DIR)

DB_PATH = os.path.join(DATA_DIR, "journal.db")
GEOJSON_0_PATH = os.path.join(BASE_DIR, "ne_10m_admin_0_countries.geojson") # Pays
GEOJSON_1_PATH = os.path.join(BASE_DIR, "ne_10m_admin_1_states_provinces.geojson") # Subdivisions
MAP_HTML_PATH = os.path.join(BASE_DIR, "map.html")
ACTIVE_YEARS = 2

# Variables Globales de Session
SESSION_LOCATION = "Inconnu"
WATCHDOG_PENDING_LOCATION = None
WATCHDOG_RUNNING = True

# Cache GeoJSON
GEO_DATA_0 = None
GEO_DATA_1 = None

# -------------------------
# 1. Moteur de Géométrie (Ray Casting)
# -------------------------
def load_geojson_data():
    global GEO_DATA_0, GEO_DATA_1
    try:
        if os.path.exists(GEOJSON_0_PATH):
            with open(GEOJSON_0_PATH, "r", encoding="utf-8") as f:
                GEO_DATA_0 = json.load(f)
        if os.path.exists(GEOJSON_1_PATH):
            with open(GEOJSON_1_PATH, "r", encoding="utf-8") as f:
                GEO_DATA_1 = json.load(f)
    except Exception as e:
        print(f"[Erreur Chargement GeoJSON] {e}")

def point_in_polygon(x, y, polygon):
    inside = False
    n = len(polygon)
    p1x, p1y = polygon[0]
    for i in range(n + 1):
        p2x, p2y = polygon[i % n]
        if y > min(p1y, p2y):
            if y <= max(p1y, p2y):
                if x <= max(p1x, p2x):
                    if p1y != p2y:
                        xinters = (y - p1y) * (p2x - p1x) / (p2y - p1y) + p1x
                        if p1x == p2x or x <= xinters:
                            inside = not inside
        p1x, p1y = p2x, p2y
    return inside

def resolve_location_name(lon, lat):
    found_country = None
    found_subdiv = None

    # Pays (Admin 0)
    if GEO_DATA_0:
        for feature in GEO_DATA_0["features"]:
            geom = feature["geometry"]
            raw_polys = geom["coordinates"]
            
            target_polys = []
            if geom["type"] == "Polygon":
                target_polys = raw_polys 
            elif geom["type"] == "MultiPolygon":
                target_polys = [ring for poly in raw_polys for ring in poly]
                
            for ring in target_polys:
                 if point_in_polygon(lon, lat, ring):
                       found_country = feature["properties"].get("ADMIN", "Pays Inconnu")
                       break
            if found_country: break

    # Subdivision (Admin 1)
    if GEO_DATA_1:
        for feature in GEO_DATA_1["features"]:
            geom = feature["geometry"]
            raw_polys = geom["coordinates"]
            target_polys = []
            if geom["type"] == "Polygon":
                target_polys = raw_polys
            elif geom["type"] == "MultiPolygon":
                target_polys = [ring for poly in raw_polys for ring in poly]
            
            match = False
            for ring in target_polys:
                if point_in_polygon(lon, lat, ring): 
                    match = True
                    break
            
            if match:
                country_code = feature["properties"].get("admin")
                name = feature["properties"].get("name")
                if not found_country: found_country = country_code
                found_subdiv = name
                found_subdiv = name
                break

    if found_subdiv and found_country:
        return f"{found_subdiv}, {found_country}"
    elif found_country:
        return found_country
    return None

# -------------------------
# 2. Localisation Technique (WinRT)
# -------------------------
async def get_gps_data():
    if not geolocation: return None, None, "Module Manquant"
    
    locator = geolocation.Geolocator()
    locator.desired_accuracy_in_meters = 100
    
    try:
        pos = await locator.get_geoposition_async()
        lat = pos.coordinate.point.position.latitude
        lon = pos.coordinate.point.position.longitude
        
        src = pos.coordinate.position_source
        sources = {0: "Cellulaire", 1: "Satellite (GPS)", 2: "Wi-Fi", 3: "IP", 4: "Inconnu"}
        return lat, lon, sources.get(src, "Inconnu")
    except Exception as e:
        return None, None, str(e)

# -------------------------
# 3. Outils Interface & Sécurité
# -------------------------
def strict_input_yes_no(prompt_text):
    attempts = 0
    while attempts < 5:
        choice = input(prompt_text).strip().upper()
        if choice == 'O': return True
        if choice == 'N': return False
        attempts += 1
        print(f"   [!] Touche invalide. Tapez O ou N ({5 - attempts} essais restants)")
    print("   [!] Trop d'erreurs. Réponse par défaut : NON.")
    return False

def manual_selection_wizard():
    if not GEO_DATA_1 or not PromptSession:
        return input("Mode manuel simple. Entrez le lieu : ").strip()

    session = PromptSession()
    
    # Pays
    countries = sorted(list(set(f["properties"]["admin"] for f in GEO_DATA_1["features"])))
    completer_c = WordCompleter(countries, ignore_case=True)
    
    print("\n--- Sélection Manuelle ---")
    selected_country = None
    while True:
        c = session.prompt("Pays : ", completer=completer_c)
        match = next((x for x in countries if x.lower() == c.lower()), None)
        if match:
            selected_country = match
            break
        print("Pays non trouvé. Veuillez sélectionner dans la liste.")

    # Région
    subdivs = sorted([f["properties"]["name"] for f in GEO_DATA_1["features"] 
                      if f["properties"]["admin"] == selected_country])
    
    if not subdivs: return selected_country

    completer_s = WordCompleter(subdivs, ignore_case=True)
    
    # CORRECTION : Boucle de validation stricte pour la région aussi
    while True:
        s = session.prompt(f"Région ({selected_country}) [Entrée pour ignorer] : ", completer=completer_s)
        if not s.strip(): 
            return selected_country
        
        match_s = next((x for x in subdivs if x.lower() == s.lower()), None)
        if match_s:
            return f"{match_s}, {selected_country}"
        
        print("Région inconnue. Veuillez choisir dans la liste ou laisser vide.")

# -------------------------
# 4. Le Gardien (Thread)
# -------------------------
def watchdog_process():
    global WATCHDOG_PENDING_LOCATION
    
    # Chemin du fichier de log des coordonnées (NOUVEAU)
    LOG_FILE = os.path.join(DATA_DIR, "coords_history.txt")

    time.sleep(2) # Init delay
    while WATCHDOG_RUNNING:
        try:
            if geolocation:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                lat, lon, src = loop.run_until_complete(get_gps_data())
                loop.close()

                if lat is not None:
                    detected = resolve_location_name(lon, lat)
                    
                    # --- NOUVEAU : Enregistrement dans le fichier txt ---
                    try:
                        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                        with open(LOG_FILE, "a", encoding="utf-8") as f:
                            f.write(f"[{timestamp}] Lat: {lat:.5f}, Lon: {lon:.5f} | Lieu: {detected}\n")
                    except Exception as e:
                        print(f"[Erreur Log Coords] {e}")
                    # ----------------------------------------------------

                    if detected and detected != SESSION_LOCATION:
                        if detected != WATCHDOG_PENDING_LOCATION:
                            WATCHDOG_PENDING_LOCATION = detected
            time.sleep(60)
        except Exception:
            time.sleep(10) # Retry delay

def check_watchdog_alert():
    global SESSION_LOCATION, WATCHDOG_PENDING_LOCATION
    if WATCHDOG_PENDING_LOCATION and WATCHDOG_PENDING_LOCATION != SESSION_LOCATION:
        print("\n" + "*"*50)
        print(f"[Gardien] Changement détecté : {WATCHDOG_PENDING_LOCATION}")
        print("*"*50)
        if strict_input_yes_no("Mettre à jour le lieu ? (O/N) : "):
            SESSION_LOCATION = WATCHDOG_PENDING_LOCATION
            print(f" -> Lieu mis à jour : {SESSION_LOCATION}")
        else:
            print(" -> Lieu conservé.")
        WATCHDOG_PENDING_LOCATION = None

# -------------------------
# 5. Utilitaires Dates (Fonction ORIGINALE restaurée)
# -------------------------
def parse_date_expression(expr: str):
    if not expr: return None
    today = datetime.now()
    s = expr.lower().strip().replace("–", "-").replace("—", "-")
    
    if s in ("aujourd'hui", "aujourd hui"): return today.strftime("%Y-%m-%d")
    if s == "hier": return (today - timedelta(days=1)).strftime("%Y-%m-%d")
    if s in ("avant-hier", "avant hier"): return (today - timedelta(days=2)).strftime("%Y-%m-%d")
    if "semaine dernière" in s or "semaine derniere" in s: return (today - timedelta(days=7)).strftime("%Y-%m-%d")
    
    mois = {"janvier":1, "fevrier":2, "février":2, "mars":3, "avril":4, "mai":5, "juin":6,
            "juillet":7, "aout":8, "août":8, "septembre":9, "octobre":10, "novembre":11, "decembre":12, "décembre":12}
    for mname, mnum in mois.items():
        if mname in s:
            m = re.search(r"(\d{1,2})", s)
            if m:
                try:
                    jour = int(m.group(1))
                    year = today.year
                    date = datetime(year, mnum, jour)
                    if date > today: date = datetime(year - 1, mnum, jour)
                    return date.strftime("%Y-%m-%d")
                except: pass
    
    iso_match = re.search(r"(\d{4}-\d{2}-\d{2})", s)
    if iso_match: return iso_match.group(1)
        
    short_match = re.search(r"(\d{1,2})[\/\-\s](\d{1,2})(?:[\/\-\s](\d{2,4}))?", s)
    if short_match:
        try:
            d, m = int(short_match.group(1)), int(short_match.group(2))
            y = int(short_match.group(3)) if short_match.group(3) else today.year
            if y < 100: y += 2000
            return datetime(y, m, d).strftime("%Y-%m-%d")
        except: pass
    return None

# -------------------------
# 6. Fonctions Database (Fonctions ORIGINALES restaurées)
# -------------------------
def init_db():
    conn = sqlite3.connect(DB_PATH)
    conn.execute("CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, time TEXT, location TEXT, chunk_index INTEGER, text_blob BLOB, text_plain TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS archives (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, time TEXT, location TEXT, chunk_index INTEGER, text_blob BLOB, text_plain TEXT)")
    try: conn.execute("ALTER TABLE entries ADD COLUMN location TEXT")
    except: pass
    try: conn.execute("ALTER TABLE archives ADD COLUMN location TEXT")
    except: pass
    conn.commit()
    return conn

def add_entry(conn, text):
    now = datetime.now()
    blob = zlib.compress(text.encode("utf-8"))
    conn.execute("INSERT INTO entries (date, time, location, chunk_index, text_blob, text_plain) VALUES (?, ?, ?, 0, ?, ?)",
                 (now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S"), SESSION_LOCATION, blob, text))
    conn.commit()
    print(f"[Sauvegardé] {now.strftime('%H:%M')}| {SESSION_LOCATION}")

def decompress_text(blob):
    try: return zlib.decompress(blob).decode("utf-8")
    except: return blob.decode("utf-8") if isinstance(blob, bytes) else str(blob)

def archive_old(conn, years=ACTIVE_YEARS):
    cutoff = (datetime.now() - timedelta(days=365*years)).strftime("%Y-%m-%d")
    cur = conn.execute("SELECT id, date, time, location, chunk_index, text_blob, text_plain FROM entries WHERE date < ?", (cutoff,))
    rows = cur.fetchall()
    if not rows:
        print("[Archive] Rien à archiver.")
        return
    for rid, d, t, l, idx, blob, plain in rows:
        conn.execute("INSERT INTO archives (date, time, location, chunk_index, text_blob, text_plain) VALUES (?, ?, ?, ?, ?, ?)", 
                     (d, t, l, idx, blob, plain))
        conn.execute("DELETE FROM entries WHERE id = ?", (rid,))
    conn.commit()
    print(f"[Archive] {len(rows)} entrées archivées.")

def rappelle_archive(conn, arg=""):
    sql = "SELECT date, time, location, text_blob FROM archives"
    params = ()
    if arg:
        sql += " WHERE text_plain LIKE ? OR location LIKE ?"
        params = (f"%{arg}%", f"%{arg}%")
    sql += " ORDER BY date, time"
    cur = conn.execute(sql, params)
    rows = cur.fetchall()
    if not rows: print("Rien dans les archives.")
    for d, t, l, b in rows: print(f"[Archive] {d} {t} ({l}): {decompress_text(b)}")

def rappeltxt(conn, filename="journal.txt"):
    try:
        cur = conn.execute("SELECT date, time, location, text_blob FROM entries ORDER BY date, time")
        with open(filename, "w", encoding="utf-8") as f:
            for d, t, l, b in cur.fetchall():
                f.write(f"{d} {t} [{l}] : {decompress_text(b)}\n")
        print(f"[Export] Terminé : {filename}")
    except Exception as e:
        print(f"[Erreur Export] {e}")

# -------------------------
# 7. Carte Intégrée (CORRECTION MAJEURE: Non-bloquante)
# -------------------------
def open_internal_map():
    map_script_code = f"""
import sys
import os
try:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtCore import QUrl
except ImportError:
    sys.exit(1)

app = QApplication(sys.argv)
view = QWebEngineView()
file_path = r"{MAP_HTML_PATH}"
view.load(QUrl.fromLocalFile(file_path))
view.setWindowTitle("Carte du Journal (Indépendante)")
view.resize(1024, 768)
view.show()
sys.exit(app.exec())
"""
    print("[Système] Lancement de la carte dans une fenêtre détachée...")
    try:
        subprocess.Popen([sys.executable, "-c", map_script_code])
        print("[Système] Carte active. Vous pouvez continuer à utiliser le journal.")
    except Exception as e:
        print(f"[Erreur] Impossible de lancer la carte : {e}")

# -------------------------
# 8. Séquence de Démarrage
# -------------------------
def run_full_location_sequence():
    print("--- Recherche de position ---")
    lat, lon, src = asyncio.run(get_gps_data())
    if lat:
        name = resolve_location_name(lon, lat)
        if name:
            print(f"[Succès] {name} (Source: {src})")
            return name
        print(f"[Info] Coordonnées OK ({src}) mais lieu inconnu.")
    else:
        print(f"[Échec Auto] Raison: {src}")

    if strict_input_yes_no("Réessayer auto ? (O/N) : "):
        return run_full_location_sequence()
    if strict_input_yes_no("Saisir manuellement ? (O/N) : "):
        return manual_selection_wizard()
    return "Inconnu"

# -------------------------
# 9. Boucle Principale
# -------------------------
def main():
    global SESSION_LOCATION, WATCHDOG_RUNNING
    load_geojson_data()
    SESSION_LOCATION = run_full_location_sequence()
    
    t = threading.Thread(target=watchdog_process, daemon=True)
    t.start()
    
    conn = init_db()
    print(f"\n=== JOURNAL DE BORD ===\nLieu: {SESSION_LOCATION}")
    print("Commandes: 'carte', 'relocaliser', 'rappelle', 'rappelle_archive', 'rappeltxt', 'archive', 'quit'.")

    # --- CONFIGURATION TOUCHE (Pas d'historique flèche haut) ---
    session = None
    if PromptSession:
        # On définit des bindings pour "manger" l'événement flèche haut/bas
        kb = KeyBindings()
        @kb.add('up')
        def _(event):
            pass # Ne rien faire
        @kb.add('down')
        def _(event):
            pass # Ne rien faire
            
        session = PromptSession(key_bindings=kb)

    try:
        while True:
            try:
                # Utilisation de PromptSession si dispo (pour bloquer la flèche haut)
                # Sinon fallback sur input()
                if session:
                    cmd = session.prompt("\n>>> ").strip()
                else:
                    cmd = input("\n>>> ").strip()
            except (KeyboardInterrupt, EOFError): break
            
            if not cmd: continue
            low = cmd.lower()

            # --- Nouvelles Commandes ---
            if low in ("quit", "exit"):
                break
            
            if low == "carte":
                open_internal_map()
                continue
            
            if low == "relocaliser":
                print("--- Relocalisation ---")
                SESSION_LOCATION = run_full_location_sequence()
                print(f"Nouveau lieu: {SESSION_LOCATION}")
                continue

            # --- Commandes Existantes Restaurées ---
            if low.startswith("rappelle_archive"):
                arg = cmd[len("rappelle_archive"):].strip()
                rappelle_archive(conn, arg)
                continue

            if low.startswith("archive"):
                archive_old(conn)
                continue

            if low.startswith("rappeltxt"):
                arg = cmd[len("rappeltxt"):].strip()
                rappeltxt(conn, arg if arg else "journal.txt")
                continue

            if low.startswith("rappelle"):
                arg = cmd[len("rappelle"):].strip()
                # 1. Tout
                if arg == "tout":
                    cur = conn.execute("SELECT date, time, location, text_blob FROM entries ORDER BY date, time")
                    for d, t, l, b in cur.fetchall(): print(f" - {d} {t} [{l}] : {decompress_text(b)}")
                    continue
                # 2. Date
                parsed = parse_date_expression(arg)
                if parsed:
                    print(f"[Recherche Date] {parsed}")
                    cur = conn.execute("SELECT date, time, location, text_blob FROM entries WHERE date = ?", (parsed,))
                    for d, t, l, b in cur.fetchall(): print(f" - {t} [{l}] : {decompress_text(b)}")
                    continue
                # 3. Texte / Lieu
                print(f"[Recherche Texte] '{arg}'")
                cur = conn.execute("SELECT date, time, location, text_blob FROM entries WHERE text_plain LIKE ? OR location LIKE ?", (f"%{arg}%", f"%{arg}%"))
                for d, t, l, b in cur.fetchall(): print(f" - {d} {t} [{l}] : {decompress_text(b)}")
                continue

            # --- Enregistrement ---
            txt = cmd[11:].strip() if low.startswith("enregistre ") else cmd
            add_entry(conn, txt)
            check_watchdog_alert()

    finally:
        WATCHDOG_RUNNING = False
        conn.close()
        print("Fermeture.")

if __name__ == "__main__":
    main()