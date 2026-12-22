import sys
import time
import asyncio
from datetime import datetime

print("=== DIAGNOSTIC SYSTÈME JOURNAL ===")
print(f"Heure du test : {datetime.now().strftime('%H:%M:%S')}")

# 1. Test des imports et modules
print("\n[1/3] Vérification des modules...")
try:
    from PySide6.QtMultimedia import QMediaDevices, QCamera
    from PySide6.QtWidgets import QApplication
    print("✅ PySide6 Multimedia : OK")
except ImportError:
    print("❌ PySide6 Multimedia : ABSENT (pip install PySide6)")

try:
    import winrt.windows.devices.geolocation as geolocation
    print("✅ Windows WinRT (GPS) : OK")
except ImportError:
    print("⚠️ Windows WinRT : ABSENT (Optionnel, mais recommandé)")

# Initialisation d'une application invisible pour les tests Qt
app = QApplication(sys.argv)

# 2. Test Audio et Vidéo (Le cœur de votre blocage)
print("\n[2/3] Test des périphériques (Qt)...")
try:
    video_devices = QMediaDevices.videoInputs()
    audio_devices = QMediaDevices.audioInputs()

    print(f"📹 Caméras détectées : {len(video_devices)}")
    for i, dev in enumerate(video_devices):
        print(f"   - [{i}] {dev.description()}")

    print(f"🎤 Micros détectés : {len(audio_devices)}")
    for i, dev in enumerate(audio_devices):
        print(f"   - [{i}] {dev.description()}")

    if len(video_devices) == 0:
        print("❌ AUCUNE CAMÉRA TROUVÉE. C'est pourquoi l'UI reste bloquée sur 'initialisation'.")
    
except Exception as e:
    print(f"❌ Erreur lors du scan des périphériques : {e}")

# 3. Test du GPS (WinRT)
print("\n[3/3] Test de la Géolocalisation (Timeout 10s)...")
async def test_gps():
    try:
        if not geolocation:
            return "Non installé"
        locator = geolocation.Geolocator()
        # On force une attente courte pour le test
        pos = await locator.get_geoposition_async()
        return f"✅ Succès : {pos.coordinate.latitude}, {pos.coordinate.longitude}"
    except Exception as e:
        return f"❌ Erreur GPS : {e} (Vérifiez si la localisation est activée dans Windows)"

try:
    loop = asyncio.new_event_loop()
    res = loop.run_until_complete(asyncio.wait_for(test_gps(), timeout=10))
    print(res)
except asyncio.TimeoutError:
    print("❌ Timeout : Le service GPS Windows ne répond pas.")
except Exception as e:
    print(f"❌ Erreur boucle async : {e}")

print("\n=== FIN DU DIAGNOSTIC ===")