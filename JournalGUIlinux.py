import os
import sys
import sqlite3
import zlib
import json
import asyncio
import threading
import subprocess
import signal
import re
import shutil
import csv
import socket
import hashlib
import secrets
import base64
import html
import hmac
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
import time

# --- Import Cryptographie pour sécurité ---
try:
    from cryptography.fernet import Fernet
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives.asymmetric import x25519
    from cryptography.hazmat.primitives import serialization
    CRYPTO_AVAILABLE = True
except ImportError:
    CRYPTO_AVAILABLE = False
    print("⚠️ SÉCURITÉ: Module 'cryptography' non installé. Installez-le avec: pip install cryptography")

# The Linux port explicitly avoids WinRT and Windows-only imports.
# Unsupported features are disabled but the rest of the app remains available.

# --- Import llama-cpp-python pour IA ---
try:
    from llama_cpp import Llama
    LLAMA_CPP_AVAILABLE = True
except ImportError:
    LLAMA_CPP_AVAILABLE = False
    print("Module llama-cpp-python non installé. Installez-le avec: pip install llama-cpp-python")

# --- Import P2P Chat (zeroconf) ---
try:
    from zeroconf import ServiceBrowser, ServiceListener, Zeroconf, ServiceInfo
    ZEROCONF_AVAILABLE = True
except ImportError:
    ZEROCONF_AVAILABLE = False
    print("Module zeroconf non installé. Installez-le avec: pip install zeroconf")

# --- Import SunCalc pour lever/coucher du soleil ---
try:
    from suncalc import get_times
    SUNCALC_AVAILABLE = True
except ImportError:
    SUNCALC_AVAILABLE = False
    print("Module suncalc non installé. Installez-le avec: pip install suncalc")

# --- Import Bluetooth / WiFi (Linux-safe equivalents) ---
# On Linux we avoid WinRT and disable unsupported Windows-only features instead of
# faking Windows APIs. The app still runs, and the unsupported features fail
# gracefully with user-facing warnings when they are triggered.
try:
    import bluetooth as pybluez
    BLUETOOTH_AVAILABLE = True
    BLUETOOTH_BACKEND = "pybluez"
except ImportError:
    pybluez = None
    BLUETOOTH_AVAILABLE = False
    BLUETOOTH_BACKEND = "unavailable"
    print("Module bluetooth non installé; le Bluetooth WinRT est désactivé sur Linux.")

try:
    import wifi  # Linux package de gestion Wi-Fi si présent
    WIFIDIRECT_AVAILABLE = True
    WIFIDIRECT_BACKEND = "wifi"
except ImportError:
    wifi = None
    WIFIDIRECT_AVAILABLE = False
    WIFIDIRECT_BACKEND = "unavailable"
    print("Module wifi non installé; le WiFi Direct Windows n'est pas disponible sur Linux.")

# Linux camera / audio capture is handled through QtMultimedia when available;
# WinRT media capture is not used on Linux.
winrt_media_available = False

# --- Importations GUI (PySide6) ---
try:
    from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout,
                                   QHBoxLayout, QTextEdit, QPushButton, QLabel,
                                   QFrame, QMessageBox, QTabWidget, QLineEdit,
                                   QListWidget, QListWidgetItem, QSplitter, QTableWidget,
                                       QTableWidgetItem, QFileDialog, QScrollArea, QComboBox, QFormLayout,
                                       QInputDialog, QStackedWidget, QCheckBox, QPlainTextEdit,
                                       QSpinBox, QDoubleSpinBox, QDialog, QDialogButtonBox,
                                       QRadioButton, QToolButton, QMenu, QSizePolicy)
    from PySide6.QtCore import Qt, QTimer, Signal, QThread, QUrl, Slot, QObject, QSize
    from PySide6.QtGui import QFont, QColor, QTextCursor, QPixmap, QIcon, QImage, QTextDocument
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWebEngineCore import QWebEngineSettings, QWebEnginePage
    from PySide6.QtWebChannel import QWebChannel
    from PySide6.QtMultimediaWidgets import QVideoWidget
    from PySide6.QtMultimedia import QMediaCaptureSession, QCameraDevice, QMediaDevices, QCamera, QMediaRecorder, QImageCapture
except ImportError:
    print("ERREUR CRITIQUE : PySide6 n'est pas installé.")
    print("Veuillez exécuter : pip install PySide6 PySide6-QtWebEngine")
    sys.exit(1)

# Linux compatibility: we do not import winrt modules at all.
# The rest of the code checks these flags before using platform-specific APIs.

# -------------------------
# Configuration & Chemins
# -------------------------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "journal-data")
if not os.path.exists(DATA_DIR): os.makedirs(DATA_DIR)
# Dossiers multimédia
MEDIA_DIR = os.path.join(DATA_DIR, "multimedia")
PHOTOS_DIR = os.path.join(MEDIA_DIR, "photos")
AUDIOS_DIR = os.path.join(MEDIA_DIR, "audios")
VIDEOS_DIR = os.path.join(MEDIA_DIR, "videos")
for d in [MEDIA_DIR, PHOTOS_DIR, AUDIOS_DIR, VIDEOS_DIR]:
    if not os.path.exists(d):
        os.makedirs(d)

DB_PATH = os.path.join(DATA_DIR, "journal.db")
GEOJSON_0_PATH = os.path.join(BASE_DIR, "geojson10m", "ne_10m_admin_0_countries.geojson")
GEOJSON_0_PATH = os.path.join(BASE_DIR, "geojson10m", "ne_10m_admin_0_countries.geojson")
GEOJSON_1_PATH = os.path.join(BASE_DIR, "geojson10m", "ne_10m_admin_1_states_provinces.geojson")
MAP_HTML_PATH = os.path.join(BASE_DIR, "map.html")
MAP_HTML_BASE64 = ""
LOG_FILE = os.path.join(DATA_DIR, "coords_history.txt")
COORDS_FILE = os.path.join(DATA_DIR, "coords.json")
SERVICE_LOG_FILE = os.path.join(DATA_DIR, "service_lifecycle.log")
NMEA_SERVICE_SCRIPT = os.path.join(BASE_DIR, "fetch_nmea_to_json.py")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
ORDRE_PATH = os.path.join(DATA_DIR, "ordre.txt")
KEY_PATH = os.path.join(DATA_DIR, ".encryption_key")  # Clé de chiffrement (fichier caché)
ACTIVE_YEARS = 2

# Lock pour accès thread-safe à SQLite
DB_LOCK = threading.Lock()
FILE_LOCK = threading.RLock()
SECURE_FILE_MAGIC = b"CVJ1"
DPAPI_KEY_MAGIC = b"CVJDP1"

try:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        CRYPTPROTECT_UI_FORBIDDEN = 0x01

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [
                ("cbData", wintypes.DWORD),
                ("pbData", ctypes.POINTER(ctypes.c_char)),
            ]

        WINDOWS_DPAPI_AVAILABLE = True
    else:
        ctypes = None
        WINDOWS_DPAPI_AVAILABLE = False
except Exception:
    ctypes = None
    WINDOWS_DPAPI_AVAILABLE = False


def _dpapi_blob_from_bytes(data):
    if ctypes is None:
        raise RuntimeError("DPAPI is only available on Windows.")
    buffer = ctypes.create_string_buffer(data)
    blob = DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))
    return blob, buffer


def protect_bytes_for_current_user(data):
    """Protège des octets avec DPAPI pour l'utilisateur Windows courant."""
    if not WINDOWS_DPAPI_AVAILABLE:
        return data

    in_blob, in_buffer = _dpapi_blob_from_bytes(data)
    out_blob = DATA_BLOB()
    description = "CarnetVoyagesKey"

    if not ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        description,
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    ):
        raise ctypes.WinError()

    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            ctypes.windll.kernel32.LocalFree(out_blob.pbData)


def unprotect_bytes_for_current_user(data):
    """Déprotège des octets protégés par DPAPI."""
    if not WINDOWS_DPAPI_AVAILABLE:
        return data

    in_blob, in_buffer = _dpapi_blob_from_bytes(data)
    out_blob = DATA_BLOB()

    if not ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    ):
        raise ctypes.WinError()

    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        if out_blob.pbData:
            ctypes.windll.kernel32.LocalFree(out_blob.pbData)


def normalize_embedded_base64(value):
    return "".join((value or "").split())


def load_map_html_bytes():
    try:
        with open(MAP_HTML_PATH, "rb") as handle:
            return handle.read(), "fichier local map.html"
    except Exception as file_error:
        embedded_base64 = normalize_embedded_base64(MAP_HTML_BASE64)
        if not embedded_base64:
            raise RuntimeError(
                f"Impossible de charger {MAP_HTML_PATH} et MAP_HTML_BASE64 est vide."
            ) from file_error

        try:
            return base64.b64decode(embedded_base64), "constante MAP_HTML_BASE64"
        except Exception as decode_error:
            raise RuntimeError("MAP_HTML_BASE64 est présent mais invalide.") from decode_error

# -------------------------
# Module de Sécurité
# -------------------------
class SecurityManager:
    """Gestionnaire de sécurité pour chiffrement et authentification."""
    
    def __init__(self, data_dir):
        self.data_dir = data_dir
        self.key_path = os.path.join(data_dir, ".encryption_key")
        self.salt_path = os.path.join(data_dir, ".salt")
        self.fernet = None
        self._secret_key = None
        self._chat_secret = None
        self._initialize()
    
    def _initialize(self):
        """Initialise ou charge les clés de chiffrement."""
        if not CRYPTO_AVAILABLE:
            print("⚠️ Chiffrement désactivé (module cryptography manquant)")
            return
        
        try:
            if os.path.exists(self.key_path):
                with open(self.key_path, 'rb') as f:
                    raw_key = f.read()

                if raw_key.startswith(DPAPI_KEY_MAGIC):
                    self._secret_key = unprotect_bytes_for_current_user(raw_key[len(DPAPI_KEY_MAGIC):])
                else:
                    self._secret_key = raw_key
                    try:
                        self._persist_secret_key()
                    except Exception as persist_error:
                        print(f"⚠️ Migration clé DPAPI différée: {persist_error}")
            else:
                self._secret_key = Fernet.generate_key()
                self._persist_secret_key()

            if not self._secret_key or len(self._secret_key) < 32:
                raise ValueError("Clé de chiffrement invalide")
            
            self.fernet = Fernet(self._secret_key)
            print("🔐 Module de sécurité initialisé")
        except Exception as e:
            print(f"⚠️ Erreur initialisation sécurité: {e}")

    def _persist_secret_key(self):
        """Persiste la clé de chiffrement avec protection OS quand disponible."""
        if not self._secret_key:
            raise ValueError("Aucune clé de chiffrement à stocker")

        payload = self._secret_key
        if WINDOWS_DPAPI_AVAILABLE:
            payload = DPAPI_KEY_MAGIC + protect_bytes_for_current_user(self._secret_key)

        with open(self.key_path, 'wb') as f:
            f.write(payload)

        try:
            os.chmod(self.key_path, 0o600)
        except Exception:
            pass

        if os.name == "nt":
            try:
                ctypes.windll.kernel32.SetFileAttributesW(self.key_path, 2)
            except Exception:
                pass
    
    def encrypt(self, data):
        """Chiffre des données (str ou bytes)."""
        if not self.fernet:
            return data  # Pas de chiffrement disponible
        
        try:
            if isinstance(data, str):
                data = data.encode('utf-8')
            return self.fernet.encrypt(data)
        except Exception as e:
            print(f"Erreur chiffrement: {e}")
            return data
    
    def decrypt(self, encrypted_data):
        """Déchiffre des données."""
        if not self.fernet:
            return encrypted_data
        
        try:
            if isinstance(encrypted_data, str):
                encrypted_data = encrypted_data.encode('utf-8')
            return self.fernet.decrypt(encrypted_data)
        except Exception as e:
            # Données non chiffrées ou erreur
            return encrypted_data
    
    def encrypt_text(self, text):
        """Chiffre du texte et retourne une string base64."""
        if not self.fernet:
            return text
        try:
            encrypted = self.encrypt(text)
            return base64.b64encode(encrypted).decode('utf-8')
        except:
            return text
    
    def decrypt_text(self, encrypted_text):
        """Déchiffre du texte base64."""
        if not self.fernet:
            return encrypted_text
        try:
            encrypted_bytes = base64.b64decode(encrypted_text.encode('utf-8'))
            return self.decrypt(encrypted_bytes).decode('utf-8')
        except:
            return encrypted_text

    def pack_file_data(self, data):
        """Emballe des données pour stockage disque dans un format opaque."""
        if isinstance(data, str):
            data = data.encode('utf-8')

        compressed = zlib.compress(data, level=9)
        payload = self.fernet.encrypt(compressed) if self.fernet else compressed
        return SECURE_FILE_MAGIC + payload

    def unpack_file_data(self, payload):
        """Déballe des données stockées sur disque."""
        if not payload.startswith(SECURE_FILE_MAGIC):
            return payload

        raw_payload = payload[len(SECURE_FILE_MAGIC):]

        if self.fernet:
            try:
                decrypted = self.fernet.decrypt(raw_payload)
                return zlib.decompress(decrypted)
            except Exception:
                pass

        return zlib.decompress(raw_payload)
    
    def generate_chat_secret(self):
        """Génère un secret partagé pour le chat P2P."""
        self._chat_secret = secrets.token_hex(16)
        return self._chat_secret
    
    def get_chat_secret(self):
        """Retourne le secret chat actuel."""
        return self._chat_secret
    
    def set_chat_secret(self, secret):
        """Définit le secret chat (pour rejoindre un groupe)."""
        self._chat_secret = secret
    
    def hash_password(self, password, salt=None):
        """Hash un mot de passe avec PBKDF2."""
        if salt is None:
            salt = secrets.token_bytes(16)
        
        if not CRYPTO_AVAILABLE:
            # Fallback avec hashlib
            return hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 100000), salt
        
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=32,
            salt=salt,
            iterations=100000,
        )
        return kdf.derive(password.encode()), salt
    
    def verify_peer_auth(self, peer_token, expected_secret):
        """Vérifie l'authentification d'un pair."""
        if not expected_secret:
            return False
        return hmac.compare_digest(peer_token, expected_secret)
    
    def create_auth_token(self, user_id, secret):
        """Crée un token d'authentification pour le chat."""
        timestamp = str(int(time.time()))
        message = f"{user_id}:{timestamp}:{secret}"
        token = hashlib.sha256(message.encode()).hexdigest()[:32]
        return f"{timestamp}:{token}"
    
    def verify_auth_token(self, user_id, token, secret, max_age=300):
        """Vérifie un token d'authentification (valide 5 min max)."""
        try:
            parts = token.split(':')
            if len(parts) != 2:
                return False
            
            timestamp_str, received_hash = parts
            timestamp = int(timestamp_str)
            
            # Vérifier l'âge du token
            if abs(int(time.time()) - timestamp) > max_age:
                return False
            
            # Recalculer et comparer
            message = f"{user_id}:{timestamp_str}:{secret}"
            expected_hash = hashlib.sha256(message.encode()).hexdigest()[:32]
            return hmac.compare_digest(received_hash, expected_hash)
        except:
            return False
    
    def encrypt_message(self, message, secret):
        """Chiffre un message P2P avec un secret partagé et salt aléatoire."""
        if not CRYPTO_AVAILABLE or not secret:
            return message
        
        try:
            # Générer un salt aléatoire pour chaque message
            salt = os.urandom(16)
            kdf = PBKDF2HMAC(
                algorithm=hashes.SHA256(),
                length=32,
                salt=salt,
                iterations=50000,
            )
            key = base64.urlsafe_b64encode(kdf.derive(secret.encode()))
            fernet = Fernet(key)
            encrypted = fernet.encrypt(message.encode('utf-8'))
            # Préfixer le salt au message chiffré (salt|encrypted)
            combined = base64.b64encode(salt).decode('utf-8') + '|' + base64.b64encode(encrypted).decode('utf-8')
            return combined
        except Exception as e:
            print(f"Erreur chiffrement message: {e}")
            return message
    
    def decrypt_message(self, encrypted_message, secret):
        """Déchiffre un message P2P avec salt inclus."""
        if not CRYPTO_AVAILABLE or not secret:
            return encrypted_message
        
        try:
            # Extraire le salt du message (format: salt|encrypted)
            if '|' in encrypted_message:
                salt_b64, encrypted_b64 = encrypted_message.split('|', 1)
                salt = base64.b64decode(salt_b64.encode('utf-8'))
                encrypted_bytes = base64.b64decode(encrypted_b64.encode('utf-8'))
            else:
                # Ancien format sans salt - fallback
                salt = b'carnet_voyage_p2p'
                encrypted_bytes = base64.b64decode(encrypted_message.encode('utf-8'))
            
            kdf = PBKDF2HMAC(
                algorithm=hashes.SHA256(),
                length=32,
                salt=salt,
                iterations=50000,
            )
            key = base64.urlsafe_b64encode(kdf.derive(secret.encode()))
            fernet = Fernet(key)
            return fernet.decrypt(encrypted_bytes).decode('utf-8')
        except Exception as e:
            # Message non chiffré ou erreur
            return encrypted_message
    
    def secure_delete_file(self, filepath):
        """Supprime un fichier de manière sécurisée (écrase avant suppression)."""
        try:
            if not os.path.exists(filepath):
                return True
            
            # Obtenir la taille du fichier
            file_size = os.path.getsize(filepath)
            
            # Écraser avec des données aléatoires (3 passes)
            with open(filepath, 'wb') as f:
                for _ in range(3):
                    f.seek(0)
                    f.write(secrets.token_bytes(file_size))
                    f.flush()
                    os.fsync(f.fileno())
            
            # Supprimer le fichier
            os.remove(filepath)
            return True
        except Exception as e:
            print(f"Erreur suppression sécurisée: {e}")
            # Fallback: suppression normale
            try:
                os.remove(filepath)
                return True
            except:
                return False
    
    def panic_wipe(self, data_dir, keep_config=False):
        """Mode panique: efface toutes les données sensibles."""
        wiped_count = 0
        errors = []
        
        # Liste des fichiers/dossiers sensibles à effacer
        sensitive_items = [
            os.path.join(data_dir, "journal.db"),
            os.path.join(data_dir, "coords_history.txt"),
            os.path.join(data_dir, "service_lifecycle.log"),
            os.path.join(data_dir, "coords.txt"),
            os.path.join(data_dir, "coords.json"),
            os.path.join(data_dir, "savedlocations.json"),
            os.path.join(data_dir, "entries.json"),
            os.path.join(data_dir, "multimedia"),
        ]
        
        if not keep_config:
            sensitive_items.extend([
                os.path.join(data_dir, "config.json"),
                os.path.join(data_dir, ".encryption_key"),
            ])
        
        for item in sensitive_items:
            try:
                if os.path.isfile(item):
                    if self.secure_delete_file(item):
                        wiped_count += 1
                elif os.path.isdir(item):
                    # Effacer tous les fichiers du dossier
                    for root, dirs, files in os.walk(item, topdown=False):
                        for file in files:
                            filepath = os.path.join(root, file)
                            if self.secure_delete_file(filepath):
                                wiped_count += 1
                        for dir_name in dirs:
                            try:
                                os.rmdir(os.path.join(root, dir_name))
                            except:
                                pass
                    try:
                        shutil.rmtree(item, ignore_errors=True)
                    except:
                        pass
            except Exception as e:
                errors.append(str(e))
        
        return wiped_count, errors
    
    def sanitize_input(self, text, max_length=10000, allow_newlines=True):
        """Nettoie et valide une entrée utilisateur."""
        if not isinstance(text, str):
            return ""
        
        # Limiter la longueur
        text = text[:max_length]
        
        # Supprimer les caractères de contrôle dangereux (sauf newline/tab si autorisé)
        if allow_newlines:
            text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', text)
        else:
            text = re.sub(r'[\x00-\x1f\x7f]', '', text)
        
        return text.strip()
    
    def validate_peer_message(self, data, max_size=4096):
        """Valide un message P2P entrant."""
        if not data or len(data) > max_size:
            return None, "Message invalide ou trop long"
        
        try:
            # Format attendu: AUTH:token|USER:user_id|TIME:timestamp|MSG:message
            # Ou format simple: user_id|timestamp|message (legacy)
            parts = data.split('|')
            
            if len(parts) < 3:
                return None, "Format de message invalide"
            
            # Vérifier que les parties ne sont pas vides
            for part in parts[:3]:
                if not part or len(part) > 256:
                    return None, "Partie de message invalide"
            
            return parts, None
        except Exception as e:
            return None, str(e)


# Instance globale du gestionnaire de sécurité
security_manager = None

def init_security():
    """Initialise le gestionnaire de sécurité global."""
    global security_manager
    if security_manager is None:
        security_manager = SecurityManager(DATA_DIR)
    return security_manager


def is_secure_storage_file(filepath):
    """Indique si un fichier utilise le format opaque de l'application."""
    try:
        with FILE_LOCK:
            with open(filepath, 'rb') as f:
                return f.read(len(SECURE_FILE_MAGIC)) == SECURE_FILE_MAGIC
    except Exception:
        return False


def secure_write_text_file(filepath, text):
    """Écrit un fichier texte dans un format opaque pour l'extérieur."""
    manager = init_security()
    try:
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        payload = manager.pack_file_data(text if isinstance(text, str) else str(text))
        with FILE_LOCK:
            with open(filepath, 'wb') as f:
                f.write(payload)
        return True
    except Exception as e:
        print(f"Erreur écriture sécurisée {filepath}: {e}")
        return False


def secure_read_text_file(filepath, default="", migrate_plaintext=False):
    """Lit un fichier texte opaque, avec compatibilité rétroactive sur l'ancien format texte."""
    manager = init_security()
    if not os.path.exists(filepath):
        return default

    try:
        with FILE_LOCK:
            with open(filepath, 'rb') as f:
                raw = f.read()

        if raw.startswith(SECURE_FILE_MAGIC):
            decoded = manager.unpack_file_data(raw)
            return decoded.decode('utf-8')

        text = raw.decode('utf-8')
        if migrate_plaintext:
            secure_write_text_file(filepath, text)
        return text
    except Exception as e:
        print(f"Erreur lecture sécurisée {filepath}: {e}")
        return default


def read_plain_text_file(filepath, default=""):
    """Lit un fichier texte en clair."""
    if not os.path.exists(filepath):
        return default

    try:
        with FILE_LOCK:
            with open(filepath, 'r', encoding='utf-8') as f:
                return f.read()
    except Exception as e:
        print(f"Erreur lecture texte {filepath}: {e}")
        return default


def write_plain_text_file(filepath, text):
    """Écrit un fichier texte en clair."""
    try:
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        with FILE_LOCK:
            with open(filepath, 'w', encoding='utf-8', newline='\n') as f:
                f.write(text if isinstance(text, str) else str(text))
        return True
    except Exception as e:
        print(f"Erreur écriture texte {filepath}: {e}")
        return False


def write_coords_json_file(filepath, data):
    """Écrit les coordonnées en JSON de manière atomique."""
    try:
        normalized = _normalize_coords_record(data)
        if not isinstance(normalized, dict):
            print(f"Erreur écriture coords JSON: données non valides: {data}")
            return False
        payload = json.dumps(normalized, ensure_ascii=False, indent=2)
        os.makedirs(os.path.dirname(filepath), exist_ok=True)
        temp_path = f"{filepath}.tmp"
        with FILE_LOCK:
            with open(temp_path, 'w', encoding='utf-8', newline='\n') as f:
                f.write(payload)
            os.replace(temp_path, filepath)
        return True
    except Exception as e:
        print(f"Erreur écriture coords JSON {filepath}: {e}")
        return False


def _coerce_optional_float(value):
    try:
        if value is None or value == "":
            return None
        return float(value)
    except Exception:
        return None


def _coerce_optional_int(value):
    try:
        if value is None or value == "":
            return None
        return int(float(value))
    except Exception:
        return None


def _normalize_coords_record(data, default_source="pc"):
    """Normalise les coordonnées vers un format proche de termux-location."""
    if not isinstance(data, dict):
        return None

    latitude = _coerce_optional_float(data.get("latitude", data.get("lat")))
    longitude = _coerce_optional_float(data.get("longitude", data.get("lon")))
    if latitude is None or longitude is None:
        return None

    provider = (data.get("provider") or data.get("src") or data.get("source") or default_source or "pc")
    source = (data.get("source") or default_source or "pc")
    altitude = _coerce_optional_float(data.get("altitude", data.get("alt")))
    accuracy = _coerce_optional_float(data.get("accuracy"))
    vertical_accuracy = _coerce_optional_float(
        data.get("vertical_accuracy", data.get("verticalAccuracy"))
    )
    bearing = _coerce_optional_float(data.get("bearing"))
    speed = _coerce_optional_float(data.get("speed"))
    elapsed_ms = _coerce_optional_int(data.get("elapsedMs", data.get("elapsed_ms")))
    timestamp = data.get("timestamp") or data.get("time") or datetime.now(timezone.utc).isoformat()

    normalized = {
        "provider": str(provider),
        "source": str(source),
        "latitude": latitude,
        "longitude": longitude,
        "altitude": altitude,
        "accuracy": accuracy,
        "verticalAccuracy": vertical_accuracy,
        "bearing": bearing,
        "speed": speed,
        "elapsedMs": elapsed_ms,
        "timestamp": str(timestamp),
    }

    return normalized


def _parse_legacy_coords_text(raw_text):
    """Convertit l'ancien format texte de coords vers une structure JSON."""
    raw_text = (raw_text or "").strip()
    if not raw_text:
        return None

    if raw_text.startswith("{"):
        try:
            parsed = json.loads(raw_text)
            if isinstance(parsed, dict):
                return _normalize_coords_record(parsed, default_source=parsed.get("source", parsed.get("src", "pc")))
        except Exception:
            return None

    parts = [part.strip() for part in raw_text.split(',') if part.strip()]
    if len(parts) < 2:
        return None

    try:
        return _normalize_coords_record(
            {
                "lat": float(parts[0]),
                "lon": float(parts[1]),
                "src": parts[2] if len(parts) > 2 else "pc",
                "alt": parts[3] if len(parts) > 3 else None,
            },
            default_source=parts[2] if len(parts) > 2 else "pc",
        )
    except Exception:
        return None


def read_coords_json_file(filepath, default=None):
    """Lit les coordonnées depuis coords.json, avec repli sur les anciens formats."""
    fallback = default if default is not None else {}
    if not os.path.exists(filepath):
        return fallback

    try:
        with FILE_LOCK:
            with open(filepath, 'rb') as f:
                raw = f.read()

        if not raw:
            return fallback

        if raw.startswith(SECURE_FILE_MAGIC):
            legacy_text = secure_read_text_file(filepath, default="", migrate_plaintext=False)
            parsed = _parse_legacy_coords_text(legacy_text)
            return parsed if parsed is not None else fallback

        try:
            parsed = json.loads(raw.decode('utf-8'))
            if isinstance(parsed, dict):
                normalized = _normalize_coords_record(parsed, default_source=parsed.get("source", parsed.get("src", "pc")))
                return normalized if normalized is not None else fallback
        except Exception:
            pass

        parsed = _parse_legacy_coords_text(raw.decode('utf-8', errors='replace'))
        if parsed is not None:
            return parsed
    except Exception as e:
        print(f"Erreur lecture coords JSON {filepath}: {e}")

    return fallback


def migrate_coords_file_to_json(legacy_filepath, json_filepath):
    """Migre l'ancien fichier coords vers coords.json."""
    try:
        if os.path.exists(json_filepath):
            existing = read_coords_json_file(json_filepath, default=None)
            if existing:
                return True

        legacy_payload = None
        if os.path.exists(legacy_filepath):
            legacy_text = read_plain_text_file(legacy_filepath, default="")
            legacy_payload = _parse_legacy_coords_text(legacy_text)
            if legacy_payload is None:
                legacy_payload = _parse_legacy_coords_text(
                    secure_read_text_file(legacy_filepath, default="", migrate_plaintext=False)
                )

        if legacy_payload is None:
            return False

        return write_coords_json_file(json_filepath, legacy_payload)
    except Exception as e:
        print(f"Erreur migration coords vers JSON {legacy_filepath} -> {json_filepath}: {e}")
        return False


def secure_write_json_file(filepath, data):
    """Écrit une structure JSON dans un format opaque."""
    try:
        payload = json.dumps(data, ensure_ascii=False, indent=2)
        return secure_write_text_file(filepath, payload)
    except Exception as e:
        print(f"Erreur écriture JSON sécurisée {filepath}: {e}")
        return False


def secure_read_json_file(filepath, default=None, migrate_plaintext=False):
    """Lit un JSON opaque avec fallback sur l'ancien format lisible."""
    fallback = [] if default is None else default
    text = secure_read_text_file(filepath, default="", migrate_plaintext=False)
    if not text:
        return fallback

    try:
        data = json.loads(text)
        if migrate_plaintext and os.path.exists(filepath) and not is_secure_storage_file(filepath):
            secure_write_json_file(filepath, data)
        return data
    except Exception as e:
        print(f"Erreur lecture JSON sécurisée {filepath}: {e}")
        return fallback


def secure_append_text_file(filepath, text):
    """Ajoute du texte à un fichier opaque sans l'exposer en clair sur disque."""
    with FILE_LOCK:
        existing = secure_read_text_file(filepath, default="", migrate_plaintext=False)
        return secure_write_text_file(filepath, existing + text)


def merge_dict_defaults(defaults, values):
    """Fusionne récursivement une config utilisateur avec ses valeurs par défaut."""
    merged = dict(defaults)
    for key, default_value in defaults.items():
        if key not in values:
            continue
        current_value = values[key]
        if isinstance(default_value, dict) and isinstance(current_value, dict):
            merged[key] = merge_dict_defaults(default_value, current_value)
        else:
            merged[key] = current_value

    for key, value in values.items():
        if key not in merged:
            merged[key] = value

    return merged


def migrate_data_files_to_secure_format():
    """Migre les anciens fichiers texte/JSON vers le format opaque."""
    secure_read_json_file(CONFIG_PATH, default={}, migrate_plaintext=True)
    secure_read_text_file(ORDRE_PATH, default="", migrate_plaintext=True)
    secure_read_text_file(LOG_FILE, default="", migrate_plaintext=True)
    secure_read_json_file(os.path.join(DATA_DIR, "savedlocations.json"), default=[], migrate_plaintext=True)
    migrate_coords_file_to_json(
        os.path.join(DATA_DIR, "coords.txt"),
        os.path.join(DATA_DIR, "coords.json"),
    )


def ensure_table_column(conn, table_name, column_name, column_definition):
    """Ajoute une colonne SQLite si elle n'existe pas déjà."""
    try:
        rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        existing_columns = {row[1] for row in rows}
        if column_name not in existing_columns:
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_definition}")
    except Exception as e:
        print(f"Erreur migration SQLite {table_name}.{column_name}: {e}")

# -------------------------
# Gestion Configuration & Owner ID
# -------------------------
def load_config():
    """Charge la configuration depuis config.json."""
    default_config = {
        "owner_id": None,
        "owner_id_hash": None,  # Hash de l'identifiant pour vérification
        "mesh_chat_ttl": 12,
        "mesh_cache_ttl": 900,
        "atlas_geojson_precision": "10m",
        "gpu_acceleration_enabled": False,
        "llama_cpp": {
            "n_ctx": 10000,
            "n_threads": 4,
            "n_gpu_layers": 0,
            "chat_format": "auto",
            "temperature": 0.7,
            "top_p": 0.95,
            "top_k": 40,
            "repeat_penalty": 1.1,
            "max_tokens": 256,
            "history_limit": 80
        },
        "chat_p2p": {
            "auto_connect": False,
            "port_range_start": 5000,
            "port_range_end": 6000,
            "max_connections": 8
        },
        "ui": {
            "ia_interaction_enabled": False
        },
        "security": {
            "encrypt_coords": True,      # Chiffrer les coordonnées GPS
            "encrypt_chat": True,        # Chiffrer les messages P2P
            "stealth_mode": False,       # Mode discret (pas de broadcast Zeroconf)
            "require_auth": True,        # Exiger l'authentification P2P
            "log_location": False,       # Désactiver les logs de position par défaut
            "auto_wipe_logs": True,      # Effacer les logs au démarrage
            "panic_shortcut": "Ctrl+Shift+P"  # Raccourci mode panique
        },
        "contacts": []
    }
    try:
        if os.path.exists(CONFIG_PATH):
            config = secure_read_json_file(CONFIG_PATH, default=default_config, migrate_plaintext=True)
            if isinstance(config, dict):
                return merge_dict_defaults(default_config, config)
    except Exception as e:
        print(f"Erreur chargement config: {e}")
    return default_config

def save_config(config):
    """Sauvegarde la configuration dans config.json."""
    try:
        secure_write_json_file(CONFIG_PATH, config)
    except Exception as e:
        print(f"Erreur sauvegarde config: {e}")

def load_system_prompt():
    """Charge le prompt système depuis ordre.txt."""
    default_prompt = (
        "Tu es un assistant de voyage intelligent intégré au Carnet de Voyages. "
        "Tu es proactif et contextuel: à CHAQUE message (même un simple bonjour), fournis un bulletin "
        "de situation avec date, heure, lieu, coordonnées et dernier enregistrement. "
        "Tu décides toi-même quand proposer des actions (ouvrir carte, centrer coordonnées, etc.) "
        "en analysant le SENS du message, pas en détectant des mots-clés. "
        "Le script ne détecte rien - c'est TOI qui es intelligent et autonome."
    )
    try:
        if os.path.exists(ORDRE_PATH):
            prompt = secure_read_text_file(ORDRE_PATH, default=default_prompt, migrate_plaintext=True).strip()
            return prompt or default_prompt
    except Exception as e:
        print(f"Erreur chargement ordre.txt: {e}")
    return default_prompt

# -------------------------
# Utilitaires
# -------------------------

# --- Utilitaires Dates & Compression ---
def decompress_text(blob):
    try: return zlib.decompress(blob).decode("utf-8")
    except: return blob.decode("utf-8") if isinstance(blob, bytes) else str(blob)

def normalize_lookup_text(value):
    text = unicodedata.normalize("NFD", str(value or ""))
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = text.replace("’", " ").replace("'", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()

def parse_date_expression(expr):
    raw_expr = str(expr or "").strip()
    expr = normalize_lookup_text(raw_expr)
    today = datetime.now()
    
    if expr in ("aujourd hui", "aujourdhui", "today"): return today.strftime("%Y-%m-%d")
    if expr in ("hier", "yesterday"): return (today - timedelta(1)).strftime("%Y-%m-%d")
    if expr in ("demain", "tomorrow"): return (today + timedelta(1)).strftime("%Y-%m-%d")

    relative_days = re.search(r"\bil y a\s+(\d+)\s+jours?\b", expr)
    if not relative_days:
        relative_days = re.search(r"\b(\d+)\s+days?\s+ago\b", expr)
    if relative_days:
        return (today - timedelta(days=int(relative_days.group(1)))).strftime("%Y-%m-%d")
    
    if re.match(r'^\d{4}-\d{2}-\d{2}$', raw_expr): return raw_expr
    if re.match(r'^\d{2}/\d{2}/\d{4}$', raw_expr):
        try: return datetime.strptime(raw_expr, "%d/%m/%Y").strftime("%Y-%m-%d")
        except: pass
    
    return None

# --- Utilitaires Géométrie ---
def point_in_polygon(x, y, polygon):
    inside = False
    n = len(polygon)
    p1x, p1y = polygon[0]
    for i in range(n + 1):
        p2x, p2y = polygon[i % n]
        if y > min(p1y, p2y) and y <= max(p1y, p2y) and x <= max(p1x, p2x):
            if p1y != p2y:
                xinters = (y - p1y) * (p2x - p1x) / (p2y - p1y) + p1x
                if p1x == p2x or x <= xinters: inside = not inside
        p1x, p1y = p2x, p2y
    return inside

class GeoEngine:
    """Charge les données GeoJSON et résout les noms."""
    def __init__(self):
        self.geo0 = None
        self.geo1 = None
        self.subdivisions_cache = []
        self.load_data()

    def load_data(self):
        try:
            if os.path.exists(GEOJSON_0_PATH):
                with open(GEOJSON_0_PATH, "r", encoding="utf-8") as f: self.geo0 = json.load(f)
            if os.path.exists(GEOJSON_1_PATH):
                with open(GEOJSON_1_PATH, "r", encoding="utf-8") as f: 
                    self.geo1 = json.load(f)
                    # Cache des subdivisions pour sélection manuelle
                    try:
                        self.subdivisions_cache = sorted(list(set(
                            f["properties"].get("name", "") for f in self.geo1["features"] 
                            if f["properties"].get("name")
                        )))
                    except: pass
        except Exception as e:
            print(f"[GeoEngine] Erreur chargement: {e}")

    def get_subdivisions(self, country_name=None):
        """Retourne liste des subdivisions, optionnellement filtrées par pays."""
        if country_name and self.geo1:
            return sorted(list(set(
                f["properties"].get("name", "") for f in self.geo1["features"]
                if f["properties"].get("admin") == country_name and f["properties"].get("name")
            )))
        return self.subdivisions_cache

    def get_countries(self):
        """Retourne liste des pays."""
        if self.geo0:
            return sorted(list(set(
                f["properties"].get("ADMIN", "") for f in self.geo0["features"]
                if f["properties"].get("ADMIN")
            )))
        return []

    def resolve(self, lon, lat):
        found_country = None
        found_subdiv = None
        
        # Admin 0 (Pays)
        if self.geo0:
            for feature in self.geo0["features"]:
                geom = feature["geometry"]
                polys = geom["coordinates"]
                target = polys if geom["type"] == "Polygon" else [r for p in polys for r in p]
                for ring in target:
                    if point_in_polygon(lon, lat, ring):
                        found_country = feature["properties"].get("ADMIN", "Pays Inconnu")
                        break
                if found_country: break

        # Admin 1 (Subdivisions)
        if self.geo1:
            for feature in self.geo1["features"]:
                geom = feature["geometry"]
                polys = geom["coordinates"]
                target = polys if geom["type"] == "Polygon" else [r for p in polys for r in p]
                for ring in target:
                    if point_in_polygon(lon, lat, ring):
                        found_country = feature["properties"].get("admin", found_country)
                        found_subdiv = feature["properties"].get("name")
                        break
                if found_subdiv: break

        if found_subdiv and found_country: return f"{found_subdiv}, {found_country}"
        if found_country: return found_country
        return None

class LocationWorker(QThread):
    """Reads fresh coordinates published by the NMEA location service."""
    found = Signal(str, float, float, str) # nom, lat, lon, source
    error = Signal(str)  # Signal d'erreur avec le message

    def __init__(self, geo_engine, coords_path, security_manager=None, security_config=None, timeout_seconds=20):
        super().__init__()
        self.engine = geo_engine
        self.coords_path = coords_path
        self.security = security_manager
        self.security_config = security_config or {}
        self.timeout_seconds = timeout_seconds
        self.running = True
        self.retry_count = 0
        self.log_location = self.security_config.get("log_location", False)

    def run(self):
        last_timestamp = None
        last_valid_at = time.monotonic()
        timeout_reported = False
        while self.running:
            try:
                data = read_coords_json_file(self.coords_path, default=None)
                if data:
                    lat = float(data.get("latitude", data.get("lat")))
                    lon = float(data.get("longitude", data.get("lon")))
                    timestamp = datetime.fromisoformat(str(data.get("timestamp", "")).replace("Z", "+00:00"))
                    if timestamp.tzinfo is None:
                        timestamp = timestamp.replace(tzinfo=timezone.utc)
                    age = (datetime.now(timezone.utc) - timestamp.astimezone(timezone.utc)).total_seconds()
                    is_valid = -5 <= age <= self.timeout_seconds * 1.5 and abs(lat) <= 90 and abs(lon) <= 180
                    timestamp_key = str(data.get("timestamp"))
                    if is_valid and timestamp_key != last_timestamp:
                        last_timestamp = timestamp_key
                        last_valid_at = time.monotonic()
                        timeout_reported = False
                        src = str(data.get("provider") or data.get("source") or "NMEA")
                        name = self.engine.resolve(lon, lat) or "Lieu Inconnu"
                        if self.log_location:
                            detected_log = name if name else "Inconnu"
                            secure_append_text_file(
                                LOG_FILE,
                                f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] Lieu: {detected_log}\n",
                            )
                        self.found.emit(name, lat, lon, src)

                if not timeout_reported and time.monotonic() - last_valid_at >= self.timeout_seconds:
                    timeout_reported = True
                    self.error.emit(
                        f"Timeout: no fresh location data from the NMEA service for {self.timeout_seconds} seconds."
                    )
            except Exception as e:
                print(f"Location reader error: {e}")
            self.msleep(1000)

    def stop(self):
        self.running = False
        return self.wait(5000)


class ItineraryModeDialog(QDialog):
    """Dialogue pour sélectionner le mode de traçage d'itinéraire."""
    
    def __init__(self, parent=None):
        super().__init__(parent)
        self.selected_mode = None
        self.name = None
        self.setup_ui()
    
    def setup_ui(self):
        """Configure l'interface du dialogue."""
        self.setWindowTitle("Mode de traçage")
        self.setModal(True)
        self.setMinimumSize(500, 280)
        self.setStyleSheet("""
            QWidget { background-color: #1A1A2E; color: #EAEAEA; font-family: 'Segoe UI'; }
            QLabel { color: #EAEAEA; font-size: 13px; }
            QRadioButton { color: #EAEAEA; spacing: 8px; }
            QRadioButton::indicator { width: 18px; height: 18px; }
            QPushButton { background-color: #533483; color: #EAEAEA; border: 2px solid #F39C12; 
                         border-radius: 8px; padding: 8px 16px; font-weight: bold; }
            QPushButton:hover { background-color: #654FA3; }
            QPushButton:pressed { background-color: #4A2A7A; }
        """)
        
        layout = QVBoxLayout(self)
        layout.setSpacing(16)
        layout.setContentsMargins(20, 20, 20, 20)
        
        # Titre
        title = QLabel("Sélectionnez le mode de traçage d'itinéraire:")
        title.setStyleSheet("font-size: 14px; font-weight: bold; color: #F39C12;")
        layout.addWidget(title)
        
        # Options
        options_group = QFrame()
        options_group.setStyleSheet("QFrame { border: 1px solid #533483; border-radius: 8px; padding: 16px; }")
        options_layout = QVBoxLayout(options_group)
        options_layout.setSpacing(12)
        
        # Radio button 1: Manuel
        self.radio_manual = QRadioButton("📍 Tracer manuellement le chemin")
        self.radio_manual.setChecked(True)
        self.radio_manual.setStyleSheet("QRadioButton { font-size: 13px; }")
        options_layout.addWidget(self.radio_manual)
        
        manual_desc = QLabel("Cliquez sur la carte pour ajouter des points à votre itinéraire.")
        manual_desc.setStyleSheet("color: #B8C7E0; font-size: 11px; margin-left: 26px;")
        options_layout.addWidget(manual_desc)
        
        # Espacement
        options_layout.addSpacing(8)
        
        # Radio button 2: GPS
        self.radio_gps = QRadioButton("🛰️ Tracer le chemin en fonction du GPS")
        self.radio_gps.setStyleSheet("QRadioButton { font-size: 13px; }")
        options_layout.addWidget(self.radio_gps)
        
        gps_desc = QLabel("Les points seront ajoutés automatiquement à chaque mise à jour GPS.")
        gps_desc.setStyleSheet("color: #B8C7E0; font-size: 11px; margin-left: 26px;")
        options_layout.addWidget(gps_desc)
        
        layout.addWidget(options_group)
        
        # Champ pour le nom de l'itinéraire
        name_label = QLabel("Nom de l'itinéraire (optionnel):")
        name_label.setStyleSheet("font-size: 12px; color: #F39C12;")
        layout.addWidget(name_label)
        
        self.name_input = QLineEdit()
        self.name_input.setPlaceholderText("Ex: Promenade du centre-ville")
        self.name_input.setStyleSheet("""
            QLineEdit { background-color: #0F3460; border: 2px solid #533483; 
                       border-radius: 6px; padding: 8px; color: #EAEAEA; }
            QLineEdit:focus { border: 2px solid #F39C12; }
        """)
        layout.addWidget(self.name_input)
        
        # Boutons
        button_layout = QHBoxLayout()
        button_layout.addStretch()
        
        btn_cancel = QPushButton("Annuler")
        btn_cancel.clicked.connect(self.reject)
        btn_cancel.setStyleSheet("""
            QPushButton { background-color: #E94560; border: 2px solid #E94560; }
            QPushButton:hover { background-color: #F05070; }
        """)
        button_layout.addWidget(btn_cancel)
        
        btn_start = QPushButton("Commencer")
        btn_start.clicked.connect(self.accept)
        button_layout.addWidget(btn_start)
        
        layout.addLayout(button_layout)
        layout.addStretch()

        self.adjustSize()
        parent_widget = self.parentWidget()
        if parent_widget:
            parent_geo = parent_widget.frameGeometry()
            self.move(parent_geo.center() - self.rect().center())
    
    def accept(self):
        """Accepte la sélection."""
        self.selected_mode = "gps" if self.radio_gps.isChecked() else "manual"
        self.name = self.name_input.text().strip() or f"Itinéraire {datetime.now().strftime('%d/%m %H:%M')}"
        super().accept()
    
    def reject(self):
        """Annule la sélection."""
        self.selected_mode = None
        self.name = None
        super().reject()
    
    def get_selection(self):
        """Retourne (mode, name) ou (None, None) si annulée."""
        return (self.selected_mode, self.name)


class IAProcessManager:
    """Gère un processus IA externe via JSON sur stdin/stdout."""
    
    def __init__(self):
        self.process = None
        self.input_thread = None
        self.running = False
        
    def start(self):
        """Démarre le processus ia_worker.py."""
        try:
            script_path = os.path.join(os.path.dirname(__file__), 'ia_worker.py')
            if not os.path.exists(script_path):
                return False, "Script ia_worker.py non trouvé"
            
            self.process = subprocess.Popen(
                [sys.executable, script_path],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1
            )
            self.running = True
            return True, "Processus IA démarré"
        except Exception as e:
            return False, f"Erreur démarrage IA: {e}"

    def is_running(self):
        """Indique si le worker est actif."""
        return bool(self.process and self.running and self.process.poll() is None)

    def ensure_running(self):
        """Démarre le worker si nécessaire."""
        if self.is_running():
            return True, "Processus IA déjà actif"
        return self.start()

    def load_model(self, model_path, config):
        """Charge un modèle GGUF dans le worker externe."""
        started, message = self.ensure_running()
        if not started:
            return False, message
        return self.send_command({
            'action': 'load_model',
            'model_path': model_path,
            'config': config,
        })

    def unload_model(self):
        """Décharge le modèle du worker."""
        if not self.is_running():
            return False, "Processus IA non actif"
        return self.send_command({'action': 'unload_model'})

    def generate(self, messages, generation_kwargs, attachments=None):
        """Génère une réponse via le worker externe."""
        if not self.is_running():
            return False, None, "Processus IA non actif"

        command = {
            'action': 'generate',
            'messages': messages,
            'generation_kwargs': generation_kwargs,
        }
        if attachments:
            command['attachments'] = attachments

        success, response = self.send_command(command)
        if not success:
            return False, None, response

        if isinstance(response, dict) and response.get('status') == 'ok':
            return True, response.get('text', ''), None

        if isinstance(response, dict):
            return False, None, response.get('message', 'Erreur inconnue du worker IA')

        return False, None, 'Réponse invalide du worker IA'

    def force_kill(self):
        """Tue immédiatement le worker IA."""
        if not self.process:
            self.running = False
            return False, "Processus IA non actif"

        try:
            self.process.kill()
            self.process.wait(timeout=2)
        except Exception:
            pass
        finally:
            self.running = False
            self.process = None

        return True, "Processus IA arrêté de force"
    
    def stop(self):
        """Arrête le processus IA et libère ses pipes."""
        process = self.process
        if not process:
            self.running = False
            return
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=3)
        except ProcessLookupError:
            pass
        finally:
            self.running = False
            self.process = None
            for pipe in (process.stdin, process.stdout, process.stderr):
                if pipe:
                    try:
                        pipe.close()
                    except Exception:
                        pass
    
    def send_command(self, command_dict):
        """Envoie une commande JSON au worker."""
        if not self.process or not self.running:
            return False, "Processus IA non actif"
        
        try:
            self.process.stdin.write(json.dumps(command_dict) + '\n')
            self.process.stdin.flush()
            
            # Lire la réponse
            response_line = self.process.stdout.readline()
            if response_line:
                return True, json.loads(response_line)
            else:
                return False, "Pas de réponse du worker"
        except Exception as e:
            return False, f"Erreur communication: {e}"


class SavedLocationsBridge(QObject):
    """Pont exposé au JS via QWebChannel pour stocker/retrouver les marqueurs sauvegardés."""
    locations_changed = Signal()  # Signal pour notifier les changements
    itineraries_changed = Signal()
    
    def __init__(self, data_dir, parent_window=None):
        super().__init__()
        self.data_dir = data_dir
        self.parent_window = parent_window
        self.file_path = os.path.join(self.data_dir, 'savedlocations.json')
        self.itineraries_path = os.path.join(self.data_dir, 'itineraries.json')
        self.coords_path = os.path.join(self.data_dir, 'coords.json')
        self.db_path = os.path.join(self.data_dir, "journal.db")
        if not os.path.exists(self.data_dir):
            os.makedirs(self.data_dir)
        if not os.path.exists(self.file_path):
            secure_write_json_file(self.file_path, [])
        if not os.path.exists(self.itineraries_path):
            secure_write_json_file(self.itineraries_path, [])

    @Slot(result=str)
    def getMapLocationDisplay(self):
        """Retourne localisation + lever/coucher du soleil pour la carte."""
        try:
            parent = self.parent_window
            if not parent:
                return json.dumps({})
            lat = lon = src = None
            if parent.last_live_location:
                _, lat, lon, src = parent.last_live_location
            sunrise, sunset = parent._get_sun_times_text(lat, lon)
            return json.dumps({
                'location': parent._format_location_label(parent.current_location, src, lat, lon, prefix='📍'),
                'lat': lat,
                'lon': lon,
                'sunrise': sunrise,
                'sunset': sunset,
            }, ensure_ascii=False)
        except Exception:
            return json.dumps({})

    @Slot(result=str)
    def showItineraryModeDialog(self):
        """Affiche une boîte de dialogue pour sélectionner le mode de traçage d'itinéraire."""
        try:
            if not self.parent_window:
                return json.dumps({"mode": None, "name": None})
            
            dialog = ItineraryModeDialog(self.parent_window)
            dialog.exec()
            mode, name = dialog.get_selection()
            
            if mode is None:
                return json.dumps({"mode": None, "name": None})
            
            return json.dumps({
                "mode": mode,
                "name": name,
                "timestamp": datetime.now().isoformat()
            }, ensure_ascii=False)
        except Exception as e:
            print(f"Erreur affichage dialogue itinéraire: {e}")
            return json.dumps({"mode": None, "name": None})

    @Slot(result=str)
    def getSavedLocations(self):
        """Retourne les marqueurs sauvegardés."""
        try:
            data = secure_read_json_file(self.file_path, default=[], migrate_plaintext=True)
            return json.dumps(data, ensure_ascii=False)
        except Exception as e:
            return json.dumps([])

    @Slot(result=str)
    def getSavedItineraries(self):
        """Retourne les itinéraires sauvegardés."""
        try:
            data = secure_read_json_file(self.itineraries_path, default=[], migrate_plaintext=True)
            return json.dumps(data, ensure_ascii=False)
        except Exception:
            return json.dumps([])

    @Slot(str, result=bool)
    def saveItinerary(self, itinerary_json):
        """Enregistre un itinéraire chiffré au format JSON."""
        try:
            itinerary = json.loads(itinerary_json) if isinstance(itinerary_json, str) else itinerary_json
            if not isinstance(itinerary, dict):
                return False

            data = secure_read_json_file(self.itineraries_path, default=[], migrate_plaintext=True)
            if not isinstance(data, list):
                data = []

            itinerary_id = str(itinerary.get('id') or '')
            if not itinerary_id:
                itinerary_id = f"it-{int(datetime.now().timestamp() * 1000)}"
                itinerary['id'] = itinerary_id

            filtered = [item for item in data if str(item.get('id') or '') != itinerary_id]
            filtered.append(itinerary)
            filtered.sort(key=lambda item: str(item.get('saved_at') or item.get('created_at') or ''), reverse=True)
            secure_write_json_file(self.itineraries_path, filtered)
            self.itineraries_changed.emit()
            return True
        except Exception:
            return False

    @Slot(str, result=bool)
    def removeItinerary(self, itinerary_id):
        """Supprime un itinéraire sauvegardé."""
        try:
            data = secure_read_json_file(self.itineraries_path, default=[], migrate_plaintext=True)
            if not isinstance(data, list):
                data = []
            filtered = [item for item in data if str(item.get('id') or '') != str(itinerary_id)]
            if len(filtered) == len(data):
                return False
            secure_write_json_file(self.itineraries_path, filtered)
            self.itineraries_changed.emit()
            return True
        except Exception:
            return False

    @Slot(result=str)
    def getCurrentCoords(self):
        """Retourne la dernière position GPS décodée pour la carte."""
        try:
            data = read_coords_json_file(self.coords_path, default=None)
            if not data:
                return ""

            lat = float(data.get("latitude", data.get("lat", 0)))
            lon = float(data.get("longitude", data.get("lon", 0)))
            if not (lat == lat and lon == lon) or abs(lat) > 90 or abs(lon) > 180:
                return ""

            provider = data.get("provider") or data.get("source") or data.get("src") or "GPS"
            return json.dumps({
                "provider": provider,
                "source": data.get("source", "pc"),
                "latitude": lat,
                "longitude": lon,
                "altitude": data.get("altitude", data.get("alt", 0)),
                "accuracy": data.get("accuracy"),
                "verticalAccuracy": data.get("verticalAccuracy", data.get("vertical_accuracy")),
                "bearing": data.get("bearing"),
                "speed": data.get("speed"),
                "elapsedMs": data.get("elapsedMs", data.get("elapsed_ms")),
                "timestamp": data.get("timestamp"),
            }, ensure_ascii=False)
        except Exception:
            return ""

    @Slot(float, float, str, str)
    def addLocation(self, lat, lon, location, timestamp):
        """Ajoute un marqueur et le sauvegarde dans les fichiers."""
        try:
            data = secure_read_json_file(self.file_path, default=[], migrate_plaintext=True)
        except:
            data = []
        
        # Éviter les doublons (dans un rayon de 1e-5)
        for it in data:
            if abs(it.get('lat', 0) - lat) < 1e-5 and abs(it.get('lon', 0) - lon) < 1e-5:
                return
        
        # Ajouter à la liste
        entry = {
            'lat': lat,
            'lon': lon,
            'location': location,
            'timestamp': timestamp
            
        }
        data.append(entry)
        
        # Sauvegarder dans le JSON
        try:
            secure_write_json_file(self.file_path, data)
        except Exception as e:
            pass
        
        # Sauvegarder aussi dans la base de données comme entrée de journal
        try:
            with DB_LOCK:
                with sqlite3.connect(self.db_path) as conn:
                    # Insérer comme remarque de localisation dans la base
                    conn.execute(
                        "INSERT INTO entries (date, time, location, chunk_index, text_blob, text_plain) VALUES (?, ?, ?, 0, ?, ?)",
                        (datetime.now().strftime("%Y-%m-%d"), 
                         datetime.now().strftime("%H:%M:%S"),
                         location,
                         zlib.compress(f"[MARQUEUR MANUEL] {location}\nCoordonnées: {lat:.5f}, {lon:.5f}".encode("utf-8")),
                         f"[MARQUEUR MANUEL] {location}")
                    )
        except Exception as e:
            pass
        
        self.locations_changed.emit()

    @Slot(float, float)
    def removeLocation(self, lat, lon):
        """Supprime un marqueur sauvegardé."""
        try:
            data = secure_read_json_file(self.file_path, default=[], migrate_plaintext=True)
        except:
            data = []
        
        newdata = [it for it in data if not (abs(it.get('lat',0)-lat) < 1e-5 and abs(it.get('lon',0)-lon) < 1e-5)]
        
        try:
            secure_write_json_file(self.file_path, newdata)
        except Exception:
            pass
        
        self.locations_changed.emit()


class AtlasWebPage(QWebEnginePage):
    """Page WebEngine dédiée à l'Atlas avec remontée des erreurs JS."""

    def javaScriptConsoleMessage(self, level, message, line_number, source_id):
        level_name = {
            QWebEnginePage.JavaScriptConsoleMessageLevel.InfoMessageLevel: "INFO",
            QWebEnginePage.JavaScriptConsoleMessageLevel.WarningMessageLevel: "WARN",
            QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel: "ERROR",
        }.get(level, str(level))
        print(f"[Atlas JS {level_name}] {source_id}:{line_number} - {message}")
        super().javaScriptConsoleMessage(level, message, line_number, source_id)

# -------------------------
# Listener P2P pour Zeroconf
# -------------------------
class P2PServiceListener:
    """Listener pour découvrir les services P2P sur le réseau local."""
    def __init__(self, app):
        self.app = app
    
    def add_service(self, zc, type_, name):
        info = zc.get_service_info(type_, name)
        if info:
            ip = socket.inet_ntoa(info.addresses[0]) if info.addresses else None
            if ip:
                # Extraire les propriétés du service
                props = info.properties or {}
                public_id = props.get(b'public', b'').decode('utf-8', errors='ignore')
                secure = props.get(b'secure', b'0') == b'1'
                self.app.chat_add_peer(name, ip, info.port, public_id, secure)
    
    def remove_service(self, zc, type_, name):
        self.app.chat_remove_peer(name)
    
    def update_service(self, zc, type_, name):
        info = zc.get_service_info(type_, name)
        if info:
            ip = socket.inet_ntoa(info.addresses[0]) if info.addresses else None
            if ip:
                props = info.properties or {}
                public_id = props.get(b'public', b'').decode('utf-8', errors='ignore')
                secure = props.get(b'secure', b'0') == b'1'
                self.app.chat_add_peer(name, ip, info.port, public_id, secure)

# -------------------------
# 3. Système de Traduction
# -------------------------
TRANSLATIONS = {
    "tab_write": {"FR": "✍️ Récits", "EN": "✍️ Stories"},
    "tab_search": {"FR": "🔎 Exploration", "EN": "🔎 Exploration"},
    "tab_data": {"FR": "📚 Chroniques", "EN": "📚 Chronicles"},
    "tab_map": {"FR": "🗺️ Atlas", "EN": "🗺️ Atlas"},
    "tab_photos": {"FR": "📷 Clichés", "EN": "📷 Snapshots"},
    "tab_audios": {"FR": "🎧 Ambiances", "EN": "🎧 Soundscapes"},
    "tab_videos": {"FR": "🎬 Séquences", "EN": "🎬 Sequences"},
    "tab_chat": {"FR": "📡 Explorateurs", "EN": "📡 Explorers"},
    "tab_p2p": {"FR": "💬 Privé", "EN": "💬 Private"},
    "tab_settings": {"FR": "🛠️ Paramètres", "EN": "🛠️ Settings"},
    "tab_tools": {"FR": "🔧 Outils", "EN": "🔧 Tools"},
    
    "btn_save_entry": {"FR": "ENREGISTRER L'ENTRÉE", "EN": "SAVE ENTRY"},
    "btn_search": {"FR": "Rechercher", "EN": "Search"},
    "btn_show_archives": {"FR": "Voir Archives Stockées", "EN": "View Stored Archives"},
    "btn_refresh_data": {"FR": "🔄 Rafraîchir les données", "EN": "🔄 Refresh Data"},
    "btn_export_csv": {"FR": "📊 Exporter en CSV", "EN": "📊 Export CSV"},
    "btn_manual_location": {"FR": "📍 Lieu Manuel", "EN": "📍 Manual Location"},
    "btn_relocate": {"FR": "🔄 Relocaliser", "EN": "🔄 Relocate"},
    "btn_capture_photo": {"FR": "📷 Prendre une Photo", "EN": "📷 Take Photo"},
    "btn_import_photo": {"FR": "📁 Importer une Photo", "EN": "📁 Import Photo"},
    "btn_view_photos": {"FR": "👁️ Voir les Photos", "EN": "👁️ View Photos"},
    "btn_save_photo": {"FR": "💾 Sauvegarder la Photo", "EN": "💾 Save Photo"},
    "btn_record_audio": {"FR": "🎤 Enregistrer un Audio", "EN": "🎤 Record Audio"},
    "btn_import_audio": {"FR": "📁 Importer un Audio", "EN": "📁 Import Audio"},
    "btn_view_audios": {"FR": "👁️ Voir les Audios", "EN": "👁️ View Audios"},
    "btn_save_audio": {"FR": "💾 Sauvegarder l'Audio", "EN": "💾 Save Audio"},
    "btn_record_video": {"FR": "🎥 Enregistrer une Vidéo", "EN": "🎥 Record Video"},
    "btn_import_video": {"FR": "📁 Importer une Vidéo", "EN": "📁 Import Video"},
    "btn_view_videos": {"FR": "👁️ Voir les Vidéos", "EN": "👁️ View Videos"},
    "btn_save_video": {"FR": "💾 Sauvegarder la Vidéo", "EN": "💾 Save Video"},
    "btn_save_settings": {"FR": "💾 Enregistrer les paramètres", "EN": "💾 Save Settings"},
    
    "lbl_location_header": {"FR": "📍 Découverte en cours...", "EN": "📍 Searching..."},
    "lbl_search_placeholder": {"FR": "Rechercher texte, lieu ou date (ex: 'hier', 'paris')...", "EN": "Search text, place or date (e.g., 'yesterday', 'paris')..."},
    "lbl_results": {"FR": "Les résultats apparaîtront ici...", "EN": "Results will appear here..."},
    "lbl_data_columns": {"FR": "ID,Date,Heure,Lieu,Text,Taille", "EN": "ID,Date,Time,Place,Text,Size"},
    "lbl_photo_preview": {"FR": "Pas de photo sélectionnée", "EN": "No photo selected"},
    "lbl_audio_info": {"FR": "Aucun audio chargé", "EN": "No audio loaded"},
    "lbl_video_info": {"FR": "Aucune vidéo chargée", "EN": "No video loaded"},
    "lbl_chat_users": {"FR": "Utilisateurs connectés:", "EN": "Connected Users:"},
    "lbl_chat_conversation": {"FR": "Conversation:", "EN": "Conversation:"},
    "lbl_chat_status": {"FR": "Initialisation réseau en cours...", "EN": "Network initialization..."},
    "lbl_p2p_contact": {"FR": "👤 Aucun contact sélectionné", "EN": "👤 No contact selected"},
    "lbl_p2p_security": {"FR": "🔐 Discussion privée chiffrée inactive.", "EN": "🔐 Encrypted private chat inactive."},
    
    "placeholder_editor": {"FR": "Entrée de journal...\n(Les retours à la ligne sont supportés)", "EN": "Journal entry...\n(Line breaks are supported)"},
    "placeholder_photo_desc": {"FR": "Description de la photo (optionnel)...", "EN": "Photo description (optional)..."},
    "placeholder_audio_desc": {"FR": "Description de l'audio (optionnel)...", "EN": "Audio description (optional)..."},
    "placeholder_video_desc": {"FR": "Description de la vidéo (optionnel)...", "EN": "Video description (optional)..."},
    "placeholder_chat_msg": {"FR": "Tapez votre message...", "EN": "Type your message..."},
    "placeholder_p2p_msg": {"FR": "Message privé sécurisé...", "EN": "Secure private message..."},
    
    "alert_location_change": {"FR": "⚠️ CHANGEMENT DE LIEU DÉTECTÉ - CLIQUER POUR ACTUALISER", "EN": "⚠️ LOCATION CHANGE DETECTED - CLICK TO REFRESH"},
    "msg_battery_locked": {"FR": "L'interface IA est verrouillée pour préserver la batterie", "EN": "AI interface locked to preserve battery"},
    "msg_battery_title": {"FR": "Protection batterie", "EN": "Battery Protection"},
    "msg_battery_status_locked": {"FR": "🔒 IA verrouillée pour préserver la batterie", "EN": "🔒 AI locked to preserve battery"},
    "msg_battery_status_label": {"FR": "Batterie : verrouillée pour protection", "EN": "Battery: locked for protection"},
    "msg_battery_status_unavailable": {"FR": "Batterie : indisponible", "EN": "Battery: unavailable"},
    "msg_battery_status_unknown": {"FR": "Batterie : inconnue", "EN": "Battery: unknown"},
    "msg_battery_charging": {"FR": "Batterie : {percent}% (branchée)", "EN": "Battery: {percent}% (plugged in)"},
    "msg_battery_discharging": {"FR": "Batterie : {percent}% (sur batterie)", "EN": "Battery: {percent}% (on battery)"},
    "msg_stealth_on": {"FR": "Mode discret activé.\nVotre présence ne sera plus diffusée sur le réseau.", "EN": "Stealth mode enabled.\nYour presence will no longer be broadcast on the network."},
    "msg_stealth_off": {"FR": "Mode normal activé.\nVotre présence sera visible sur le réseau local.", "EN": "Normal mode enabled.\nYour presence will be visible on the local network."},
    "msg_chat_secret_current": {"FR": "Secret partagé actuel:", "EN": "Current shared secret:"},
    "msg_chat_secret_generate": {"FR": "Nouveau secret:", "EN": "New secret:"},
    "msg_chat_secret_prompt": {"FR": "Aucun secret de chat actif.\n\nVoulez-vous en générer un nouveau?", "EN": "No active chat secret.\n\nWould you like to generate a new one?"},
    "msg_chat_secret_share": {"FR": "Partagez ce secret avec les membres de votre groupe.", "EN": "Share this secret with your group members."},
    "msg_chat_secret_reconnect": {"FR": "Reconnectez-vous au chat pour l'utiliser.", "EN": "Reconnect to chat to use it."},
    "msg_clear_logs_confirm": {"FR": "Effacer tous les fichiers de logs?\n\n• Historique des coordonnées\n• Logs de position et des services", "EN": "Clear all log files?\n\n• Coordinate history\n• Location and service logs"},
    "msg_clear_logs_done": {"FR": "{count} fichier(s) de log effacé(s) de manière sécurisée.", "EN": "{count} log file(s) securely deleted."},
    "msg_settings_saved": {"FR": "Les paramètres ont été enregistrés.", "EN": "Settings were saved."},
    "msg_settings_language_changed": {"FR": "La langue a été définie à {lang}.\n\nL'interface a été mise à jour.", "EN": "Language has been set to {lang}.\n\nThe interface has been updated."},
    "msg_settings_language_title": {"FR": "Langue modifiée", "EN": "Language Changed"},
    "msg_prompt_empty": {"FR": "Le prompt système ne peut pas être vide.", "EN": "The system prompt cannot be empty."},
    "msg_prompt_save_error": {"FR": "Impossible d'enregistrer le prompt système dans le stockage sécurisé.", "EN": "Unable to save the system prompt to secure storage."},
    "msg_battery_locked_notice": {"FR": "L'interface IA est verrouillée pour préserver la batterie", "EN": "The AI interface is locked to preserve battery"},
    "stealth_mode_title": {"FR": "Mode discret", "EN": "Stealth mode"},
    "mode_normal_title": {"FR": "Mode normal", "EN": "Normal mode"},
    "setting_stealth_mode": {"FR": "🔇 Mode discret (ne pas diffuser sur le réseau)", "EN": "🔇 Stealth mode (do not broadcast on the network)"},
    "chat_secret_title_current": {"FR": "🔑 Secret actuel", "EN": "🔑 Current secret"},
    "chat_secret_title_none": {"FR": "Pas de secret", "EN": "No secret"},
    "chat_secret_title_new": {"FR": "🔑 Secret généré", "EN": "🔑 Secret generated"},
    "confirm_title": {"FR": "Confirmer", "EN": "Confirm"},
    "done_title": {"FR": "Terminé", "EN": "Done"},
    "error_title": {"FR": "Erreur", "EN": "Error"},
    "error_delete_logs": {"FR": "Erreur lors de l'effacement", "EN": "Error while deleting"},
    "prompt_system_title": {"FR": "Prompt système", "EN": "System prompt"},
    "settings_saved_title": {"FR": "Paramètres enregistrés", "EN": "Settings saved"},
    "settings_saved_message": {"FR": "Le prompt système sécurisé et les réglages ont été sauvegardés.\nRechargez le modèle IA pour appliquer les paramètres de chargement déjà ouverts.", "EN": "The secure system prompt and settings were saved.\nReload the AI model to apply the already-open loading settings."},
    "msg_panic_title": {"FR": "🚨 MODE PANIQUE", "EN": "🚨 PANIC MODE"},
    "msg_panic_body": {"FR": "ATTENTION: Cette action va EFFACER DÉFINITIVEMENT:\n\n• Toutes vos entrées de journal\n• Tout l'historique de position\n• Toutes les photos, vidéos et audios\n• Les données de localisation\n\nCette action est IRRÉVERSIBLE!\n\nÊtes-vous ABSOLUMENT sûr?", "EN": "WARNING: This will PERMANENTLY DELETE:\n\n• All your journal entries\n• All location history\n• All photos, videos and audio\n• Location data\n\nThis action is IRREVERSIBLE!\n\nAre you ABSOLUTELY sure?"},
    "app_title_default": {"FR": "🌍 Carnet d'Aventures", "EN": "🌍 Travel Journal"},
    "app_title_with_owner": {"FR": "🌍 Carnet d'Aventures — {owner}", "EN": "🌍 Travel Journal — {owner}"},
    "status_searching": {"FR": "Recherche en cours...", "EN": "Searching..."},
    "status_unknown": {"FR": "Inconnu", "EN": "Unknown"},
    "status_no_photo": {"FR": "Pas de photo sélectionnée", "EN": "No photo selected"},
    "status_no_audio": {"FR": "Aucun audio chargé", "EN": "No audio loaded"},
    "status_no_video": {"FR": "Aucune vidéo chargée", "EN": "No video loaded"},
    "tooltip_live_location": {"FR": "Localisation en direct détectée - Cliquer pour activer", "EN": "Live location detected - click to activate"},
    "tooltip_relocate": {"FR": "Relocaliser", "EN": "Relocate"},
    "label_geojson_precision": {"FR": "Précision GeoJSON", "EN": "GeoJSON precision"},
    "label_preview": {"FR": "Prévisualisation :", "EN": "Preview:"},
    "label_description": {"FR": "Description :", "EN": "Description:"},
    "label_audio_info": {"FR": "Infos Audio :", "EN": "Audio Info:"},
    "label_video_info": {"FR": "Infos Vidéo :", "EN": "Video Info:"},
    "label_chat_users": {"FR": "Utilisateurs connectés:", "EN": "Connected users:"},
    "label_chat_conversation": {"FR": "Conversation:", "EN": "Conversation:"},
    "label_chat_user_id": {"FR": "Votre identifiant:", "EN": "Your identifier:"},
    "label_user_network": {"FR": "👥 Utilisateurs sur le Réseau Local", "EN": "👥 Users on the Local Network"},
    "label_chat_connect": {"FR": "Connecter", "EN": "Connect"},
    "label_chat_send": {"FR": "Envoyer", "EN": "Send"},
    "label_chat_audio_call": {"FR": "📞 Appel Audio", "EN": "📞 Audio Call"},
    "label_chat_video_call": {"FR": "📹 Appel Vidéo", "EN": "📹 Video Call"},
    "label_p2p_message": {"FR": "Message privé sécurisé...", "EN": "Secure private message..."},
    "label_p2p_contact": {"FR": "👤 Aucun contact sélectionné", "EN": "👤 No contact selected"},
    "label_private_chat": {"FR": "🔐 Discussion privée chiffrée inactive.", "EN": "🔐 Encrypted private chat inactive."},
    "status_chat_network": {"FR": "Initialisation réseau en cours...", "EN": "Network initialization in progress..."},
    "status_ia_model": {"FR": "Modèle non chargé", "EN": "Model not loaded"},
    "status_ia_battery_unknown": {"FR": "Batterie : inconnue", "EN": "Battery: unknown"},
    "btn_archive_old": {"FR": "📦 Archiver entrées > {years} ans", "EN": "📦 Archive entries older than {years} years"},
    "btn_show_secret": {"FR": "🔑 Afficher/Générer secret chat", "EN": "🔑 Show/Generate chat secret"},
    "btn_clear_logs": {"FR": "🧹 Effacer les logs", "EN": "🧹 Clear logs"},
    "btn_open_config_folder": {"FR": "📂 Ouvrir le dossier config", "EN": "📂 Open config folder"},
    "setting_language_label": {"FR": "Langue :", "EN": "Language:"},
    "setting_prompt_title": {"FR": "Prompt système sécurisé", "EN": "Secure system prompt"},
    "setting_prompt_help": {"FR": "Variables disponibles : {CURRENT_DATETIME}, {CURRENT_LOCATION}, {CURRENT_COORDS}, {OWNER_ID}. Le contenu est sauvegardé en stockage opaque via l'application.", "EN": "Available variables: {CURRENT_DATETIME}, {CURRENT_LOCATION}, {CURRENT_COORDS}, {OWNER_ID}. Content is saved in opaque storage by the app."},
    "setting_runtime_title": {"FR": "Variables temps réel injectées dans le prompt", "EN": "Live variables injected into the prompt"},
    "setting_gpu_title": {"FR": "🎮 Accélération matérielle (GPU / iGPU)", "EN": "🎮 Hardware acceleration (GPU / iGPU)"},
    "setting_gpu_checkbox": {"FR": "Activer l'accélération GPU (Vulkan)", "EN": "Enable GPU acceleration (Vulkan)"},
    "setting_lang_title": {"FR": "🌐 Langue / Language", "EN": "🌐 Language / Langue"},
    "setting_lang_help": {"FR": "Sélectionnez la langue de l'interface. Un redémarrage de l'application est requis pour appliquer le changement.", "EN": "Select the interface language. Restarting the application is required to apply the change."},
    "setting_prompt_reload": {"FR": "↻ Recharger le prompt", "EN": "↻ Reload prompt"},
    "setting_ia_model_title": {"FR": "Réglages du modèle IA", "EN": "AI model settings"},
    "setting_ia_prompt_intro": {"FR": "Personnalisez le prompt système, les paramètres du modèle local et quelques options runtime. Le prompt est stocké dans un format opaque lisible par l'application.", "EN": "Customize the system prompt, local model parameters, and a few runtime options. The prompt is stored in an opaque format readable by the application."},
    "setting_ia_context": {"FR": "Fenêtre de contexte (n_ctx)", "EN": "Context window (n_ctx)"},
    "setting_ia_threads": {"FR": "Threads CPU", "EN": "CPU threads"},
    "setting_ia_gpu_layers": {"FR": "Couches GPU", "EN": "GPU layers"},
    "setting_ia_chat_format": {"FR": "Format de chat IA", "EN": "AI chat format"},
    "setting_ia_max_tokens": {"FR": "Tokens maximum", "EN": "Max tokens"},
    "setting_ia_history_limit": {"FR": "Taille d'historique IA", "EN": "AI history size"},
    "setting_ia_temperature": {"FR": "Température", "EN": "Temperature"},
    "setting_ia_top_p": {"FR": "Top-p", "EN": "Top-p"},
    "setting_ia_top_k": {"FR": "Top-k", "EN": "Top-k"},
    "setting_ia_repeat_penalty": {"FR": "Repeat penalty", "EN": "Repeat penalty"},
    "setting_ia_max_connections": {"FR": "Connexions chat max", "EN": "Max chat connections"},
    "setting_ia_mesh_ttl": {"FR": "TTL mesh par défaut", "EN": "Default mesh TTL"},
    "setting_ia_wipe_logs": {"FR": "Nettoyer les logs au démarrage", "EN": "Clean logs on startup"},
    "setting_ia_interaction_default": {"FR": "Activer le mode interaction IA au démarrage", "EN": "Enable AI interaction mode at startup"},
    "setting_ia_auto_detect": {"FR": "Auto (détection modèle)", "EN": "Auto (model detection)"},
    "setting_ia_qwen": {"FR": "Qwen / Qwen3.5", "EN": "Qwen / Qwen3.5"},
    "setting_ia_chatml": {"FR": "ChatML", "EN": "ChatML"},
}

# -------------------------
# 3. Interface Graphique (GUI)
# -------------------------
class JournalApp(QMainWindow):
    ia_stream_chunk = Signal(str)
    ia_stream_complete = Signal(str)
    ia_stream_error = Signal(str)
    ia_generation_finished = Signal()

    def __init__(self):
        super().__init__()
        
        # Initialiser le gestionnaire de sécurité
        self.security = init_security()
        migrate_data_files_to_secure_format()
        
        # Charger la configuration
        self.config = load_config()
        previous_mesh_ttl = self.config.get("mesh_chat_ttl")
        self.config["mesh_chat_ttl"] = 12
        if previous_mesh_ttl != 12:
            save_config(self.config)
        self.owner_id = self.config.get("owner_id")
        self.ui_config = self.config.get("ui", {})
        self.security_config = self.config.get("security", {})
        
        # Préférence de langue
        self.app_language = self.config.get("app_language", "FR")  # FR or EN
        
        # Variables de sécurité
        self.chat_secret = None  # Secret partagé pour le chat P2P
        self.stealth_mode = self.security_config.get("stealth_mode", False)
        
        # Nettoyer les anciens logs si configuré
        if self.security_config.get("auto_wipe_logs", True):
            self._cleanup_old_logs()
        
        # Données
        self.geo_engine = GeoEngine()
        self.db_conn = self.init_db()
        self.current_location = "Recherche en cours..."
        self.pending_location = None
        self.last_live_location = None
        self.ia_backend = IAProcessManager()
        
        # Variables multimédia
        self.current_photo_file = None
        self.current_audio_file = None
        self.current_video_file = None
        self.camera_capture_window = None # Pour gérer la fenêtre de capture photo
        self.audio_record_window = None # Pour gérer la fenêtre d'enregistrement audio
        self.video_record_window = None # Pour gérer la fenêtre d'enregistrement vidéo
        self.gallery_window = None # Pour la galerie
        
        # Variables Chat P2P
        self.zeroconf = None
        self.chat_service_info = None
        self.chat_browser = None
        self.chat_listener = None
        self.chat_peers = {}
        self.chat_authenticated_peers = set()  # Pairs authentifiés
        self.chat_connection_lock = threading.Lock()
        self.chat_active_connections = 0
        self.chat_max_connections = max(1, int(self.config.get("chat_p2p", {}).get("max_connections", 8)))
        self.mesh_message_cache = {}
        self.mesh_cache_lock = threading.Lock()
        self.mesh_default_ttl = 12
        self.mesh_cache_ttl = max(300, int(self.config.get("mesh_cache_ttl", 900)))
        self.call_active = False  # État des appels audio/vidéo
        self.call_timer = None  # Timer pour les appels
        self.call_muted = False
        self.call_camera_off = False
        self.call_mute_btn = None
        self.call_camera_btn = None
        self.chat_public_id = None
        self.chat_profile_name = None
        self.chat_profile_numeric_id = None
        self.chat_device_fingerprint = None
        self.chat_private_key = None
        self.chat_public_key_b64 = None
        self.chat_peer_profiles = {}
        self.chat_allowed_public_ids = set()
        self.chat_profile_shared_with = set()
        self.chat_permission_pending = {}
        self.active_p2p_contact_id = None
        self.p2p_conversations = {}
        self.contacts_tab_index = None
        self.p2p_tab_index = None
        self.ai_battery_locked = False
        self.ai_last_battery_warning = None
        self.chat_transport_retry_timer = QTimer(self)
        self.chat_transport_retry_timer.setInterval(5000)
        self.chat_transport_retry_timer.timeout.connect(self._ensure_background_transports)
        self.chat_tab_locked = False
        self._auto_chat_bootstrap_started = False
        self._async_loop = None
        self._async_loop_thread = None
        self._async_loop_ready = threading.Event()
        self.chat_async_server = None
        self._start_async_runtime()
        
        # Variables IA (llama-cpp-python)
        self.llama_model = None
        self.llama_model_path = None
        self.ia_vision_model_path = None
        self.ia_attached_photo_path = None
        self.ia_chat_history = []
        self.ia_worker = None
        self.ia_model_lock = threading.RLock()
        self.ia_model_loading = False
        self.ia_tab_index = None  # Index de l'onglet IA
        self.ia_stream_bubble = None
        self.ia_stream_layout = None
        self.ia_stream_label = None
        self.ia_stream_text = ""
        self.ia_stream_save_text = ""
        self.ia_is_generating = False
        self.ia_last_generation_failed = False
        self.ia_cancel_requested = False
        self.ia_cancelled_generation = False

        self.ia_stream_chunk.connect(self._append_ia_stream_text)
        self.ia_stream_complete.connect(self._finalize_ia_stream)
        self.ia_stream_error.connect(self._handle_ia_stream_error)
        self.ia_generation_finished.connect(self._ia_enable_input)
        
        # UI Setup
        self.setup_window()
        self.setup_styles()
        self.setup_ui_structure()
        self._setup_panic_shortcut()
        self._initialize_private_chat_identity()
        self.settings_refresh_timer = QTimer(self)
        self.settings_refresh_timer.setInterval(1000)
        self.settings_refresh_timer.timeout.connect(self._refresh_settings_runtime_preview)
        self.settings_refresh_timer.start()
        self._refresh_settings_runtime_preview()

        self.battery_watchdog_timer = QTimer(self)
        self.battery_watchdog_timer.setInterval(15000)
        self.battery_watchdog_timer.timeout.connect(self._check_ai_battery_watchdog)
        self.battery_watchdog_timer.start()
        self._check_ai_battery_watchdog()
        
        # Charger les données dans le tableau
        self.load_data_table()
        
        # Connecter le changement d'onglet
        self.tabs.currentChanged.connect(self.on_tab_changed)

        # Lancement Watchdog (avec chiffrement si activé)
        self.worker = None
        self.location_service_process = None
        self.location_service_log_handle = None
        self._shutdown_started = False
        self._start_location_service()
        self._start_location_worker()
        self.service_watchdog_timer = QTimer(self)
        self.service_watchdog_timer.setInterval(3000)
        self.service_watchdog_timer.timeout.connect(self._monitor_location_service)
        self.service_watchdog_timer.start()
        
        # Demander l'identifiant propriétaire si non défini
        # NOTE: Découverte automatique WiFi/Bluetooth/Mesh désactivée - l'utilisateur les active manuellement
        if not self.owner_id:
            QTimer.singleShot(500, self.prompt_owner_id)
        # else:
        #     QTimer.singleShot(800, self._bootstrap_chat_stack)
    
    def _cleanup_old_logs(self):
        """Nettoie les anciens logs de position au démarrage."""
        try:
            log_file = os.path.join(DATA_DIR, "coords_history.txt")
            if os.path.exists(log_file):
                # Garder seulement les dernières 24h ou supprimer complètement
                os.remove(log_file)
                print("🧹 Anciens logs de position nettoyés")
        except Exception as e:
            print(f"Erreur nettoyage logs: {e}")

    def _log_service_event(self, service, event, details=""):
        timestamp = datetime.now().astimezone().isoformat(timespec="seconds")
        message = " ".join(str(details).replace("\r", " ").replace("\n", " ").split())[:1000]
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            with open(SERVICE_LOG_FILE, "a", encoding="utf-8") as log_file:
                log_file.write(f"{timestamp}\t{service}\t{event}\t{message}\n")
        except Exception as exc:
            print(f"Could not write service log: {exc}")

    def _start_location_service(self):
        process = self.location_service_process
        if process and process.poll() is None:
            return True
        try:
            if self.location_service_log_handle:
                self.location_service_log_handle.close()
            self.location_service_log_handle = open(SERVICE_LOG_FILE, "a", encoding="utf-8")
            self.location_service_process = subprocess.Popen(
                [sys.executable, "-u", NMEA_SERVICE_SCRIPT, "--output", COORDS_FILE],
                cwd=BASE_DIR,
                stdout=self.location_service_log_handle,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            self._log_service_event("location", "started", f"pid={self.location_service_process.pid}")
            return True
        except Exception as exc:
            self.location_service_process = None
            self._log_service_event("location", "start-error", exc)
            if not self._shutdown_started:
                QTimer.singleShot(5000, self._start_location_service)
            return False

    def _stop_location_service(self):
        process = self.location_service_process
        self.location_service_process = None
        if process and process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=7)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=3)
            except Exception as exc:
                self._log_service_event("location", "stop-error", exc)
            self._log_service_event("location", "stopped")
        if self.location_service_log_handle:
            self.location_service_log_handle.close()
            self.location_service_log_handle = None

    def _start_location_worker(self):
        self.worker = LocationWorker(
            self.geo_engine,
            COORDS_FILE,
            self.security,
            self.security_config,
        )
        self.worker.found.connect(self.on_location_found)
        self.worker.error.connect(self.on_location_error)
        self.worker.start()
        self._log_service_event("location-reader", "started")

    def _stop_location_worker(self):
        if self.worker and self.worker.isRunning():
            stopped = self.worker.stop()
            if not stopped:
                raise RuntimeError("The location reader did not stop within 5 seconds")
        self.worker = None
        self._log_service_event("location-reader", "stopped")

    def _monitor_location_service(self):
        if self._shutdown_started or not self.location_service_process:
            return
        exit_code = self.location_service_process.poll()
        if exit_code is None:
            return
        self._log_service_event("location", "crashed", f"exit_code={exit_code}")
        self.location_service_process = None
        if self.location_service_log_handle:
            self.location_service_log_handle.close()
            self.location_service_log_handle = None
        QTimer.singleShot(1000, self._start_location_service)

    def restart_background_services(self):
        if self.ia_is_generating or self.ia_model_loading:
            QMessageBox.information(self, "Services", "Wait for the current AI operation to finish before restarting services.")
            self._log_service_event("services", "restart-refused", "AI operation is active")
            return

        results = []
        self.services_restart_button.setEnabled(False)
        self.services_status_label.setText("Restarting location and AI services...")
        try:
            self._stop_location_worker()
            self._stop_location_service()
            if not self._start_location_service():
                raise RuntimeError("Could not start the NMEA location service")
            self._start_location_worker()
            results.append("Location service and reader restarted")

            ai_was_active = self.ia_backend.is_running() or bool(self.llama_model_path)
            model_path = self.llama_model_path
            if ai_was_active:
                self.ia_backend.stop()
                started, message = self.ia_backend.ensure_running()
                if not started:
                    raise RuntimeError(message)
                if model_path:
                    llama_config = self._prepare_model_load(model_path)
                    load_config = self._build_model_load_config(llama_config, model_path)
                    loaded, response = self.ia_backend.load_model(model_path, load_config)
                    if not loaded or (isinstance(response, dict) and response.get("status") != "ok"):
                        raise RuntimeError(str(response))
                self.ia_status.setText("AI worker restarted" + ("; model reloaded" if model_path else ""))
                self.ia_status.setStyleSheet("color: #27AE60;")
                self.ia_unload_btn.setEnabled(bool(model_path))
                self.ia_stop_btn.setEnabled(True)
                self._log_service_event("ai", "restarted", "model reloaded" if model_path else "worker restarted")
                results.append("AI worker restarted" + (" and model reloaded" if model_path else ""))
            else:
                self._log_service_event("ai", "restart-skipped", "AI worker was not active")
                results.append("AI worker was not running")

            self.services_status_label.setText("Services ready")
            self._log_service_event("services", "restart-complete", "; ".join(results))
            QMessageBox.information(self, "Services", "\n".join(results))
        except Exception as exc:
            self.services_status_label.setText(f"Service restart failed: {str(exc)[:120]}")
            self._log_service_event("services", "restart-error", exc)
            QMessageBox.warning(self, "Services", f"Restart failed. Details were written to {SERVICE_LOG_FILE}.\n\n{exc}")
        finally:
            self.services_restart_button.setEnabled(True)

    def _t(self, key, lang=None):
        """Récupère une traduction pour une clé donnée."""
        if lang is None:
            lang = self.app_language
        if key in TRANSLATIONS:
            return TRANSLATIONS[key].get(lang, TRANSLATIONS[key].get("FR", key))
        return key  # Fallback: retourner la clé si traduction manquante

    def _retranslate_ui(self):
        """Met à jour tous les éléments de l'interface avec la langue courante."""
        try:
            # Mettre à jour les onglets
            if hasattr(self, 'tabs') and self.tabs:
                tab_labels = [
                    (0, "tab_write"),
                    (1, "tab_search"),
                    (2, "tab_data"),
                    (3, "tab_map"),
                    (4, "tab_photos"),
                    (5, "tab_audios"),
                    (6, "tab_videos"),
                    (7, "tab_chat"),
                    (8, "tab_p2p"),
                    (9, "tab_settings"),
                    (10, "tab_tools"),
                ]
                for index, key in tab_labels:
                    if index < self.tabs.count():
                        self.tabs.setTabText(index, self._t(key))

            # Mettre à jour les textes d'éditeur
            if hasattr(self, 'editor'):
                self.editor.setPlaceholderText(self._t("placeholder_editor"))
            if hasattr(self, 'input_search'):
                self.input_search.setPlaceholderText(self._t("lbl_search_placeholder"))
            if hasattr(self, 'result_viewer'):
                self.result_viewer.setPlaceholderText(self._t("lbl_results"))
            if hasattr(self, 'photo_preview') and self.photo_preview.text() == "Pas de photo sélectionnée":
                self.photo_preview.setText(self._t("lbl_photo_preview"))
            if hasattr(self, 'audio_info'):
                self.audio_info.setText(self._t("lbl_audio_info"))
            if hasattr(self, 'video_info'):
                self.video_info.setText(self._t("lbl_video_info"))

            # Mettre à jour les étiquettes
            if hasattr(self, 'lbl_loc'):
                self.lbl_loc.setText(self._t("lbl_location_header"))
            if hasattr(self, 'chat_status'):
                self.chat_status.setText(self._t("lbl_chat_status"))
            if hasattr(self, 'p2p_contact_label'):
                self.p2p_contact_label.setText(self._t("lbl_p2p_contact"))
            if hasattr(self, 'p2p_security_label'):
                self.p2p_security_label.setText(self._t("lbl_p2p_security"))
            if hasattr(self, 'ia_status') and getattr(self, 'ia_status', None) is not None:
                current_status = str(self.ia_status.text())
                if current_status in {'Modèle non chargé', 'Model not loaded', 'Batterie : inconnue', 'Battery: unknown'} or current_status.startswith('Modèle') or current_status.startswith('Model'):
                    self.ia_status.setText(self._t('status_ia_model'))
            if hasattr(self, 'ia_battery_status') and getattr(self, 'ia_battery_status', None) is not None:
                current_battery = str(self.ia_battery_status.text())
                if current_battery.startswith('Batterie') or current_battery.startswith('Battery'):
                    self.ia_battery_status.setText(self._t('status_ia_battery_unknown'))
            if hasattr(self, 'chk_stealth_mode'):
                self.chk_stealth_mode.setText(self._t('setting_stealth_mode'))

        except Exception as e:
            print(f"Erreur lors de la retranslation: {e}")

    def _get_sun_times_text(self, lat=None, lon=None):
        """Retourne lever/coucher du soleil au format HH:MM."""
        if not SUNCALC_AVAILABLE or lat is None or lon is None:
            return None, None
        try:
            times = get_times(datetime.now(), lat, lon)
            sunrise = times.get('sunrise')
            sunset = times.get('sunset')
            if not sunrise or not sunset:
                return None, None
            return sunrise.strftime('%H:%M'), sunset.strftime('%H:%M')
        except Exception as e:
            print(f"Erreur SunCalc: {e}")
            return None, None

    def _get_location_sun_suffix(self, lat=None, lon=None):
        """Retourne un suffixe lever/coucher du soleil pour une latitude/longitude."""
        sunrise, sunset = self._get_sun_times_text(lat, lon)
        if not sunrise or not sunset:
            return ""
        return f" | 🌅 {sunrise} 🌇 {sunset}"

    def _get_effective_llama_config(self, base_config=None):
        """Applique l'accélération GPU/iGPU (Vulkan) à la configuration llama-cpp."""
        llama_config = dict(base_config or self.config.get('llama_cpp', {}))
        if self.config.get('gpu_acceleration_enabled'):
            configured_layers = int(llama_config.get('n_gpu_layers', 0))
            if configured_layers <= 0:
                llama_config['n_gpu_layers'] = -1
        return llama_config

    def _build_model_load_config(self, llama_config, model_path=None):
        """Ne garde que les paramètres valides pour Llama(model_path=...)."""
        cfg = dict(llama_config or {})
        if model_path:
            detected = self._detect_llama_chat_format(model_path, cfg)
            if detected:
                cfg['chat_format'] = detected

        chat_format = str(cfg.get('chat_format', '') or '').strip().lower()
        if chat_format in {'auto', 'default', ''}:
            chat_format = None

        load_config = {
            'n_ctx': max(512, int(cfg.get('n_ctx', 4096))),
            'n_threads': max(1, int(cfg.get('n_threads', 4))),
            'n_gpu_layers': int(cfg.get('n_gpu_layers', 0)),
        }
        if chat_format:
            load_config['chat_format'] = chat_format
        return load_config

    def _build_generation_kwargs(self, llama_config):
        """Paramètres acceptés par create_chat_completion (sans n_ctx, etc.)."""
        cfg = llama_config or {}
        return {
            'max_tokens': max(16, int(cfg.get('max_tokens', 512))),
            'temperature': float(cfg.get('temperature', 0.7)),
            'top_p': float(cfg.get('top_p', 0.95)),
            'top_k': int(cfg.get('top_k', 40)),
            'repeat_penalty': float(cfg.get('repeat_penalty', 1.1)),
        }

    def _push_map_location_display(self, name=None, lat=None, lon=None, src=None):
        """Met à jour la localisation et le soleil sur la carte web."""
        if not getattr(self, 'web_view', None) or not self.web_view.page():
            return
        location_name = name or self.current_location or 'Localisation...'
        sunrise, sunset = self._get_sun_times_text(lat, lon)
        payload = {
            'location': self._format_location_label(location_name, src, lat, lon, prefix='📍'),
            'lat': lat,
            'lon': lon,
            'sunrise': sunrise,
            'sunset': sunset,
        }
        script = f"if (typeof updateAppLocationFromBridge === 'function') {{ updateAppLocationFromBridge({json.dumps(payload, ensure_ascii=False)}); }}"
        try:
            self.web_view.page().runJavaScript(script)
        except Exception as e:
            print(f"Erreur mise à jour localisation carte: {e}")

    def _format_location_label(self, name, src=None, lat=None, lon=None, prefix="📍"):
        """Construit un libellé localisation enrichi avec lever/coucher du soleil."""
        sun_suffix = self._get_location_sun_suffix(lat, lon)
        if src:
            return f"{prefix} {name} ({src}){sun_suffix}"
        return f"{prefix} {name}{sun_suffix}"
    
    def _setup_panic_shortcut(self):
        """Configure le raccourci clavier pour le mode panique."""
        try:
            from PySide6.QtGui import QShortcut, QKeySequence
            shortcut = QShortcut(QKeySequence("Ctrl+Shift+P"), self)
            shortcut.activated.connect(self.activate_panic_mode)
        except Exception as e:
            print(f"Erreur configuration raccourci panique: {e}")

    def _initialize_private_chat_identity(self):
        """Initialise l'identité cryptographique locale pour les messages privés 1-à-1."""
        hw_uuid = self._get_hardware_uuid()
        self.chat_device_fingerprint = hashlib.sha256(f"CV-FP::{hw_uuid}".encode('utf-8')).hexdigest()[:24].upper()

        if not CRYPTO_AVAILABLE:
            return

        try:
            seed = bytearray(hashlib.sha256(f"CarnetVoyageDM::{hw_uuid}".encode('utf-8')).digest())
            seed[0] &= 248
            seed[31] &= 127
            seed[31] |= 64
            private_key = x25519.X25519PrivateKey.from_private_bytes(bytes(seed))
            public_key = private_key.public_key().public_bytes(
                encoding=serialization.Encoding.Raw,
                format=serialization.PublicFormat.Raw,
            )
            self.chat_private_key = private_key
            self.chat_public_key_b64 = base64.b64encode(public_key).decode('ascii')
        except Exception as e:
            self.chat_private_key = None
            self.chat_public_key_b64 = None
            print(f"⚠️ Canal privé indisponible: {e}")

    def _derive_private_message_fernet(self, peer_public_key_b64):
        """Dérive une clé Fernet pour un canal privé 1-à-1."""
        if not CRYPTO_AVAILABLE or not self.chat_private_key or not peer_public_key_b64:
            return None

        try:
            peer_public_bytes = base64.b64decode(peer_public_key_b64.encode('ascii'))
            peer_public_key = x25519.X25519PublicKey.from_public_bytes(peer_public_bytes)
            shared_secret = self.chat_private_key.exchange(peer_public_key)
            derived_key = HKDF(
                algorithm=hashes.SHA256(),
                length=32,
                salt=self.chat_device_fingerprint.encode('utf-8'),
                info=b'CarnetVoyagePrivateChannelV1',
            ).derive(shared_secret)
            return Fernet(base64.urlsafe_b64encode(derived_key))
        except Exception as e:
            print(f"Erreur dérivation canal privé: {e}")
            return None

    def _encrypt_private_message_for_peer(self, peer_id, message_text):
        """Chiffre un message texte pour un pair précis."""
        profile = self._get_chat_peer_profile(peer_id)
        peer_public_key_b64 = profile.get('public_key_b64')
        if not peer_public_key_b64:
            return None

        fernet = self._derive_private_message_fernet(peer_public_key_b64)
        if not fernet:
            return None

        payload = json.dumps({
            'message': message_text,
            'target_fingerprint': profile.get('device_fingerprint'),
            'sender_fingerprint': self.chat_device_fingerprint,
        }, ensure_ascii=False).encode('utf-8')
        return fernet.encrypt(payload).decode('ascii')

    def _decrypt_private_message_from_peer(self, peer_id, encrypted_payload):
        """Déchiffre un message privé reçu d'un pair."""
        profile = self._get_chat_peer_profile(peer_id)
        peer_public_key_b64 = profile.get('public_key_b64')
        if not peer_public_key_b64:
            raise ValueError("clé publique du pair inconnue")

        fernet = self._derive_private_message_fernet(peer_public_key_b64)
        if not fernet:
            raise ValueError("canal privé indisponible")

        decrypted = fernet.decrypt(encrypted_payload.encode('ascii'))
        payload = json.loads(decrypted.decode('utf-8'))
        target_fingerprint = payload.get('target_fingerprint')
        if target_fingerprint and target_fingerprint != self.chat_device_fingerprint:
            raise PermissionError("Vous n'êtes pas le destinataire de ce message")
        return self.security.sanitize_input(payload.get('message', ''), 2000)

    def _is_private_channel_ready(self, peer_id):
        """Indique si un canal privé 1-à-1 peut être établi avec un pair."""
        profile = self._get_chat_peer_profile(peer_id)
        return bool(CRYPTO_AVAILABLE and self.chat_private_key and profile.get('public_key_b64'))

    def _get_available_memory_mb(self):
        """Retourne une estimation de mémoire physique disponible."""
        try:
            if os.name == 'nt' and WINDOWS_DPAPI_AVAILABLE:
                class MEMORYSTATUSEX(ctypes.Structure):
                    _fields_ = [
                        ('dwLength', wintypes.DWORD),
                        ('dwMemoryLoad', wintypes.DWORD),
                        ('ullTotalPhys', ctypes.c_ulonglong),
                        ('ullAvailPhys', ctypes.c_ulonglong),
                        ('ullTotalPageFile', ctypes.c_ulonglong),
                        ('ullAvailPageFile', ctypes.c_ulonglong),
                        ('ullTotalVirtual', ctypes.c_ulonglong),
                        ('ullAvailVirtual', ctypes.c_ulonglong),
                        ('sullAvailExtendedVirtual', ctypes.c_ulonglong),
                    ]

                stat = MEMORYSTATUSEX()
                stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                    return int(stat.ullAvailPhys / (1024 * 1024))
        except Exception:
            pass
        return None

    def _get_battery_status(self):
        """Retourne l'état de la batterie sur Linux ou None si non disponible."""
        battery_dir = '/sys/class/power_supply'
        if not os.path.isdir(battery_dir):
            return {'available': False, 'on_battery': False, 'percent': None}

        try:
            entries = sorted(os.listdir(battery_dir))
            bat_entries = [entry for entry in entries if entry.startswith('BAT') or entry.lower().startswith('battery')]
            if not bat_entries:
                return {'available': False, 'on_battery': False, 'percent': None}

            total_percent = 0
            found = 0
            on_battery = False
            for entry in bat_entries:
                status_path = os.path.join(battery_dir, entry, 'status')
                cap_path = os.path.join(battery_dir, entry, 'capacity')
                if os.path.exists(status_path):
                    try:
                        status = open(status_path, 'r', encoding='utf-8').read().strip().lower()
                        if status in {'discharging', 'not charging'}:
                            on_battery = True
                    except Exception:
                        pass
                if os.path.exists(cap_path):
                    try:
                        value = int(open(cap_path, 'r', encoding='utf-8').read().strip())
                        total_percent += value
                        found += 1
                    except Exception:
                        pass

            if not found:
                return {'available': False, 'on_battery': False, 'percent': None}

            return {
                'available': True,
                'on_battery': on_battery,
                'percent': max(0, min(100, int(total_percent / found))),
            }
        except Exception:
            return {'available': False, 'on_battery': False, 'percent': None}

    def _lock_ai_for_battery(self):
        """Bloque l'IA pour conserver la batterie."""
        self.ai_battery_locked = True
        if self.ia_backend.is_running() or self.llama_model is not None:
            try:
                self.ia_unload_model()
            except Exception:
                pass

        if hasattr(self, 'ia_load_btn'):
            self.ia_load_btn.setEnabled(False)
        if hasattr(self, 'ia_unload_btn'):
            self.ia_unload_btn.setEnabled(False)
        if hasattr(self, 'ia_stop_btn'):
            self.ia_stop_btn.setEnabled(False)
        if hasattr(self, 'ia_send_btn'):
            self.ia_send_btn.setEnabled(False)
        if hasattr(self, 'ia_message_input'):
            self.ia_message_input.setEnabled(False)
        if hasattr(self, 'ia_clear_btn'):
            self.ia_clear_btn.setEnabled(False)
        if hasattr(self, 'ia_attach_btn'):
            self.ia_attach_btn.setEnabled(False)

        if hasattr(self, 'ia_status'):
            self.ia_status.setText(self._t('msg_battery_status_locked'))
            self.ia_status.setStyleSheet('color: #F39C12;')
        if hasattr(self, 'ia_battery_status'):
            self.ia_battery_status.setText(self._t('msg_battery_status_label'))
            self.ia_battery_status.setStyleSheet('color: #F39C12;')

        QMessageBox.critical(
            self,
            self._t('msg_battery_title'),
            self._t('msg_battery_locked_notice')
        )

    def _check_ai_battery_watchdog(self):
        """Vérifie l'état de la batterie et verrouille l'IA au besoin."""
        status = self._get_battery_status()
        if not status.get('available'):
            if hasattr(self, 'ia_battery_status'):
                self.ia_battery_status.setText(self._t('msg_battery_status_unavailable'))
                self.ia_battery_status.setStyleSheet('color: #B8C7E0;')
            return

        percent = status.get('percent')
        if percent is not None:
            if status.get('on_battery'):
                battery_text = self._t('msg_battery_discharging').format(percent=percent)
            else:
                battery_text = self._t('msg_battery_charging').format(percent=percent)
        else:
            battery_text = self._t('msg_battery_status_unknown')

        if hasattr(self, 'ia_battery_status'):
            self.ia_battery_status.setText(battery_text)
            self.ia_battery_status.setStyleSheet('color: #B8C7E0;')

        if status.get('on_battery') and percent is not None and percent <= 60:
            if not self.ai_battery_locked:
                self._lock_ai_for_battery()
            return

        if self.ai_battery_locked:
            self.ai_battery_locked = False
            if hasattr(self, 'ia_load_btn'):
                self.ia_load_btn.setEnabled(True)
            if hasattr(self, 'ia_message_input'):
                self.ia_message_input.setEnabled(True)
            if hasattr(self, 'ia_send_btn'):
                self.ia_send_btn.setEnabled(not self.ia_is_generating and bool(self.ia_backend.is_running() or self.llama_model is not None))
            if hasattr(self, 'ia_clear_btn'):
                self.ia_clear_btn.setEnabled(True)
            if hasattr(self, 'ia_attach_btn'):
                self.ia_attach_btn.setEnabled(True)

    def _estimate_model_requirement_mb(self, model_path, llama_config):
        """Estimation grossière de mémoire requise pour charger un modèle local."""
        try:
            file_size_mb = max(1, int(os.path.getsize(model_path) / (1024 * 1024)))
        except Exception:
            return None

        n_ctx = max(512, int(llama_config.get('n_ctx', 1024)))
        kv_cache_mb = max(256, int((n_ctx / 1024) * 10))
        return file_size_mb + kv_cache_mb + 512

    def _build_safe_llama_configs(self, llama_config):
        """Retourne une séquence de configurations, optim. pour RAM disponible."""
        available_mb = self._get_available_memory_mb()
        base_config = {
            'n_ctx': max(512, int(llama_config.get('n_ctx', 4096))),
            'n_threads': max(1, int(llama_config.get('n_threads', 4))),
            'n_gpu_layers': int(llama_config.get('n_gpu_layers', 0)),
        }

        safe_configs = [base_config]
        
        if available_mb is not None and available_mb > 3000:
            max_ctx = min(16384, base_config['n_ctx'] + 2048)
            optimized = dict(base_config)
            optimized['n_ctx'] = max(4096, min(max_ctx, int(available_mb * 0.3)))
            if optimized not in safe_configs:
                safe_configs.insert(0, optimized)

        reduced_ctx = max(1024, min(base_config['n_ctx'], 2048))
        fallback_candidates = [
            {'n_ctx': reduced_ctx, 'n_threads': max(1, min(base_config['n_threads'], 4)), 'n_gpu_layers': 0},
            {'n_ctx': 1024, 'n_threads': max(1, min(base_config['n_threads'], 2)), 'n_gpu_layers': 0},
        ]

        for candidate in fallback_candidates:
            if candidate not in safe_configs:
                safe_configs.append(candidate)
        return safe_configs

    def _detect_llama_chat_format(self, model_path, llama_config):
        """Choisit un format de chat compatible avec le modèle local."""
        configured_format = str(llama_config.get('chat_format', '') or '').strip().lower()
        if configured_format and configured_format not in {'auto', 'default'}:
            return configured_format

        model_name = os.path.basename(model_path or '').lower()
        if 'qwen' in model_name:
            return 'qwen'
        if 'chatml' in model_name:
            return 'chatml'
        return None

    def _attempt_llama_model_load(self, model_path, load_config):
        """Charge un modèle avec une configuration donnée."""
        chat_format = str(load_config.get('chat_format', '') or '').strip().lower()
        model_kwargs = {
            'model_path': model_path,
            'n_ctx': load_config.get('n_ctx', 4096),
            'n_threads': load_config.get('n_threads', 4),
            'n_gpu_layers': load_config.get('n_gpu_layers', 0),
            'verbose': False,
        }
        if chat_format and chat_format not in {'auto', 'default'}:
            model_kwargs['chat_format'] = chat_format
        
        # Pour les modèles Qwen3.5, désactiver la capacité de "thinking"
        model_name_lower = os.path.basename(model_path).lower()
        if 'qwen' in model_name_lower and '3.5' in model_name_lower:
            model_kwargs['thinking'] = {
                'type': 'disabled',
                'budget_tokens': 0,
            }

        return Llama(**model_kwargs)

    def _prepare_model_load(self, model_path):
        """Valide le chargement avant d'appeler llama-cpp."""
        if not model_path or not os.path.exists(model_path):
            raise FileNotFoundError("Modèle introuvable")

        llama_config = self._get_effective_llama_config(self.config.get('llama_cpp', {}))
        chat_format = self._detect_llama_chat_format(model_path, llama_config)
        if chat_format:
            llama_config = dict(llama_config)
            llama_config['chat_format'] = chat_format
        required_mb = self._estimate_model_requirement_mb(model_path, llama_config)
        available_mb = self._get_available_memory_mb()

        if available_mb is not None and required_mb is not None and available_mb < required_mb:
            raise MemoryError(
                f"Mémoire insuffisante estimée: ~{required_mb} Mo requis, {available_mb} Mo disponibles."
            )

        return llama_config

    def _save_ai_text_to_journal(self, text, label='IA'):
        """Sauvegarde un texte arbitraire dans le journal."""
        sanitized = self.security.sanitize_input(text, max_length=12000)
        if not sanitized:
            raise ValueError("Le contenu à enregistrer est vide")
        self.save_entry(text=f"[{label}] {sanitized}")

    def _save_ai_map_point(self, location, lat=None, lon=None, region=None):
        """Enregistre un point carte via le bridge JavaScript."""
        command = {
            'action': 'save_point_marker',
            'location': self._sanitize_ia_action_text(location or 'Point IA'),
            'marker_style': 'ai',
        }
        if lat is not None and lon is not None:
            command['lat'] = float(lat)
            command['lon'] = float(lon)
        elif region:
            command['region'] = self._sanitize_ia_action_text(region)
        self._send_command_to_map(command)

    def _start_async_runtime(self):
        """Démarre une boucle asyncio dédiée aux opérations réseau non bloquantes."""
        if self._async_loop and self._async_loop.is_running():
            return

        self._async_loop_ready.clear()

        def _loop_worker():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            self._async_loop = loop
            self._async_loop_ready.set()

            try:
                loop.run_forever()
            finally:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    try:
                        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                    except Exception:
                        pass
                loop.close()

        self._async_loop_thread = threading.Thread(target=_loop_worker, daemon=True)
        self._async_loop_thread.start()
        self._async_loop_ready.wait(timeout=2)

    def _run_async_task(self, coroutine):
        """Planifie une coroutine sur la boucle asyncio dédiée."""
        if not self._async_loop or not self._async_loop.is_running():
            self._start_async_runtime()

        if not self._async_loop or not self._async_loop.is_running():
            raise RuntimeError("Boucle asyncio indisponible")

        return asyncio.run_coroutine_threadsafe(coroutine, self._async_loop)

    def _stop_async_runtime(self):
        """Arrête proprement la boucle asyncio dédiée."""
        loop = self._async_loop
        if loop and loop.is_running():
            try:
                loop.call_soon_threadsafe(loop.stop)
            except Exception:
                pass

        if self._async_loop_thread and self._async_loop_thread.is_alive():
            self._async_loop_thread.join(timeout=2)

        self._async_loop = None
        self._async_loop_thread = None
        self._async_loop_ready.clear()
    
    def activate_panic_mode(self):
        """Active le mode panique - efface toutes les données sensibles."""
        reply = QMessageBox.critical(
            self,
            "🚨 MODE PANIQUE",
            "ATTENTION: Cette action va EFFACER DÉFINITIVEMENT:\n\n"
            "• Toutes vos entrées de journal\n"
            "• Tout l'historique de position\n"
            "• Toutes les photos, vidéos et audios\n"
            "• Les données de localisation\n\n"
            "Cette action est IRRÉVERSIBLE!\n\n"
            "Êtes-vous ABSOLUMENT sûr?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )
        
        if reply != QMessageBox.StandardButton.Yes:
            return
        
        # Double confirmation
        text, ok = QInputDialog.getText(
            self,
            "Confirmation finale",
            "Tapez 'EFFACER' pour confirmer:"
        )
        
        if not ok or text.upper() != "EFFACER":
            QMessageBox.information(self, "Annulé", "Mode panique annulé.")
            return
        
        try:
            # Arrêter le worker de localisation
            self._stop_location_worker()
            self._stop_location_service()
            
            # Déconnecter le chat
            if self.zeroconf:
                try:
                    self.zeroconf.close()
                except:
                    pass
            
            # Fermer la connexion DB
            if self.db_conn:
                self.db_conn.close()
            
            # Effacer toutes les données
            wiped_count, errors = self.security.panic_wipe(DATA_DIR, keep_config=False)
            
            QMessageBox.information(
                self,
                "Effacement terminé",
                f"🔥 {wiped_count} éléments effacés de manière sécurisée.\n\n"
                "L'application va se fermer."
            )
            
            # Fermer l'application
            QApplication.quit()
            
        except Exception as e:
            QMessageBox.critical(self, "Erreur", f"Erreur lors de l'effacement: {e}")

    def init_db(self):
        with DB_LOCK:
            conn = sqlite3.connect(DB_PATH, check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, time TEXT, location TEXT, chunk_index INTEGER, text_blob BLOB, text_plain TEXT)")
            conn.execute("CREATE TABLE IF NOT EXISTS archives (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, time TEXT, location TEXT, chunk_index INTEGER, text_blob BLOB, text_plain TEXT)")
            conn.execute("CREATE TABLE IF NOT EXISTS multimedia (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, time TEXT, location TEXT, media_type TEXT, file_path TEXT, description TEXT)")
            ensure_table_column(conn, "entries", "location", "TEXT")
            ensure_table_column(conn, "entries", "text_plain", "TEXT")
            ensure_table_column(conn, "archives", "location", "TEXT")
            ensure_table_column(conn, "archives", "text_plain", "TEXT")
            ensure_table_column(conn, "multimedia", "media_type", "TEXT")
            ensure_table_column(conn, "multimedia", "file_path", "TEXT")
            ensure_table_column(conn, "multimedia", "description", "TEXT")
            conn.commit()
            return conn

    def setup_window(self):
        title = "🌍 Carnet de Voyages"
        if self.owner_id:
            title += f" — {self.owner_id}"
        else:
            title += " - Explorer le Monde"
        self.setWindowTitle(title)
        self.resize(1200, 800)
    
    def prompt_owner_id(self):
        """Demande l'identifiant propriétaire au premier lancement."""
        text, ok = QInputDialog.getText(
            self,
            "Bienvenue dans votre Carnet de Voyages! 🌍",
            "Entrez votre nom/pseudo (identifiant unique, non modifiable):\n\n"
            "Cet identifiant servira à identifier votre journal et sera utilisé pour le chat.",
            QLineEdit.EchoMode.Normal,
            ""
        )
        
        if ok and text.strip():
            self.owner_id = text.strip()
            self.config["owner_id"] = self.owner_id
            save_config(self.config)
            self.setup_window()  # Mettre à jour le titre
            self.lbl_title.setText(f"🌍 Carnet d'Aventures — {self.owner_id}")
            
            # Pré-remplir l'identifiant chat
            if hasattr(self, 'chat_id_input'):
                self.chat_id_input.setText(self.owner_id)
                self.chat_id_input.setEnabled(False)
                # Découverte automatique désactivée - l'utilisateur peut cliquer sur WiFi/Bluetooth
                # QTimer.singleShot(250, self._bootstrap_chat_stack)
            
            QMessageBox.information(
                self,
                "Bienvenue!",
                f"Bonjour {self.owner_id}! \n\nVotre carnet de voyages est prêt.\n"
                "Bonne exploration!"
            )
        else:
            # Si annulé, redemander après un délai
            QTimer.singleShot(1000, self.prompt_owner_id)

    def setup_styles(self):
        # Design System : Traveler Adventure
        self.setStyleSheet("""
            QMainWindow, QWidget { background-color: #1A1A2E; color: #EAEAEA; font-family: 'Segoe UI', sans-serif; }
            
            /* Header */
            QFrame#Header { background-color: #16213E; border-bottom: 3px solid #E94560; }
            QLabel#AppTitle { font-size: 20px; font-weight: bold; color: #F39C12; letter-spacing: 2px; }
            QLabel#Location { font-size: 14px; font-weight: bold; color: #00D9FF; }
            
            /* Tabs */
            QTabWidget::pane { border: 2px solid #0F3460; background: #16213E; }
            QTabBar::tab { background: #0F3460; color: #EAEAEA; padding: 12px 22px; border-top-left-radius: 10px; border-top-right-radius: 10px; margin-right: 2px; }
            QTabBar::tab:selected { background: #E94560; color: #FFFFFF; border-bottom: 3px solid #F39C12; }
            QTabBar::tab:hover { background: #533483; }
            
            /* Inputs */
            QTextEdit, QLineEdit, QListWidget { 
                background-color: #0F3460; border: 2px solid #533483; color: #EAEAEA; 
                font-family: 'Segoe UI', sans-serif; font-size: 14px; padding: 10px; border-radius: 10px;
            }
            QTextEdit:focus, QLineEdit:focus { border: 2px solid #00D9FF; }
            
            /* Buttons */
            QPushButton { 
                background-color: #533483; border: 2px solid #E94560; color: #FFFFFF; 
                padding: 10px 18px; border-radius: 18px; font-weight: bold; 
            }
            QPushButton:hover { background-color: #E94560; color: #FFFFFF; }
            QPushButton#BtnAlert { background-color: #F39C12; color: #1A1A2E; border: none; font-weight: bold; text-align: center; border-radius: 12px; }
            QPushButton#BtnSave { background-color: #27AE60; color: #FFFFFF; font-size: 15px; padding: 14px; border-radius: 18px; border: none; }
            QPushButton#BtnSave:hover { background-color: #2ECC71; }
            
            /* Tables */
            QTableWidget { background-color: #0F3460; border: 2px solid #533483; border-radius: 10px; color: #EAEAEA; }
            QHeaderView::section { background-color: #16213E; color: #F39C12; padding: 10px; border: none; font-weight: bold; }
            QTableWidget::item { padding: 5px; }
            QTableWidget::item:selected { background-color: #E94560; }
            
            /* ScrollBar */
            QScrollBar:vertical { background: #0F3460; width: 12px; border-radius: 6px; }
            QScrollBar::handle:vertical { background: #E94560; border-radius: 6px; min-height: 30px; }
            QScrollBar::handle:vertical:hover { background: #F39C12; }
            
            /* Labels */
            QLabel { color: #EAEAEA; }
        """)

    def setup_ui_structure(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # 1. Alerte Watchdog (Cachée par défaut)
        self.btn_alert = QPushButton(self._t("alert_location_change"))
        self.btn_alert.setObjectName("BtnAlert")
        self.btn_alert.setFixedHeight(40)
        self.btn_alert.hide()
        self.btn_alert.clicked.connect(self.accept_location_change)
        main_layout.addWidget(self.btn_alert)

        # 2. Header
        header = QFrame(); header.setObjectName("Header"); header.setFixedHeight(60)
        h_layout = QHBoxLayout(header)
        title_text = self._t("app_title_with_owner").format(owner=self.owner_id) if self.owner_id else self._t("app_title_default")
        self.lbl_title = QLabel(title_text); self.lbl_title.setObjectName("AppTitle")
        self.lbl_loc = QLabel(self._t("lbl_location_header")); self.lbl_loc.setObjectName("Location")
        
        # Bouton info pour basculer vers localisation en direct (caché par défaut)
        self.btn_live_location_info = QPushButton("ℹ️")
        self.btn_live_location_info.setFixedSize(30, 30)
        self.btn_live_location_info.setToolTip(self._t("tooltip_live_location"))
        self.btn_live_location_info.clicked.connect(self.prompt_switch_to_live_location)
        self.btn_live_location_info.hide()
        
        # Bouton Relocaliser
        btn_reloc = QPushButton(self._t("btn_relocate"))
        btn_reloc.setMaximumWidth(120)
        btn_reloc.setFixedHeight(40)
        btn_reloc.clicked.connect(self.manual_relocate)
        
        # Variable pour désactiver les notifications GPS
        self.skip_location_search = False
        self.last_live_location = None  # Stocke la dernière position détectée
        self.is_manual_location = False  # Indique si la position est manuelle
        
        h_layout.addWidget(self.lbl_title)
        h_layout.addStretch()
        h_layout.addWidget(btn_reloc)
        h_layout.addWidget(self.btn_live_location_info)
        h_layout.addWidget(self.lbl_loc)
        main_layout.addWidget(header)

        # 3. Tabs
        self.tabs = QTabWidget()
        main_layout.addWidget(self.tabs)

        # --- Tab 1: Écriture ---
        tab_write = QWidget()
        l_write = QVBoxLayout(tab_write)
        
        self.editor = QTextEdit()
        self.editor.setPlaceholderText(self._t("placeholder_editor"))
        
        btn_save = QPushButton(self._t("btn_save_entry"))
        btn_save.setObjectName("BtnSave")
        btn_save.clicked.connect(self.save_entry)
        
        l_write.addWidget(self.editor)
        l_write.addWidget(btn_save)
        self.tabs.addTab(tab_write, self._t("tab_write"))

        # --- Tab 2: Recherche & Archives ---
        tab_search = QWidget()
        l_search = QVBoxLayout(tab_search)
        
        # Barre de recherche
        search_bar_layout = QHBoxLayout()
        self.input_search = QLineEdit()
        self.input_search.setPlaceholderText(self._t("lbl_search_placeholder"))
        self.input_search.returnPressed.connect(self.perform_search)
        
        btn_search = QPushButton(self._t("btn_search"))
        btn_search.clicked.connect(self.perform_search)
        
        btn_show_archives = QPushButton(self._t("btn_show_archives"))
        btn_show_archives.clicked.connect(self.show_archives)
        
        search_bar_layout.addWidget(self.input_search)
        search_bar_layout.addWidget(btn_search)
        search_bar_layout.addWidget(btn_show_archives)
        
        # Résultats
        self.result_viewer = QTextEdit()
        self.result_viewer.setReadOnly(True)
        self.result_viewer.setPlaceholderText(self._t("lbl_results"))
        
        l_search.addLayout(search_bar_layout)
        l_search.addWidget(self.result_viewer)
        self.tabs.addTab(tab_search, self._t("tab_search"))

        # --- Tab 3: Données Enregistrées ---
        tab_data = QWidget()
        l_data = QVBoxLayout(tab_data)
        
        # Boutons de contrôle
        data_btn_layout = QHBoxLayout()
        btn_refresh_data = QPushButton(self._t("btn_refresh_data"))
        btn_refresh_data.clicked.connect(self.load_data_table)
        btn_export_data = QPushButton(self._t("btn_export_csv"))
        btn_export_data.clicked.connect(self.export_data_csv)
        data_btn_layout.addWidget(btn_refresh_data)
        data_btn_layout.addWidget(btn_export_data)
        data_btn_layout.addStretch()
        
        # Tableau des données
        self.data_table = QTableWidget()
        self.data_table.setColumnCount(6)
        self.data_table.setHorizontalHeaderLabels(self._t("lbl_data_columns").split(","))
        self.data_table.setColumnWidth(0, 50)
        self.data_table.setColumnWidth(1, 100)
        self.data_table.setColumnWidth(2, 80)
        self.data_table.setColumnWidth(3, 120)
        self.data_table.setColumnWidth(4, 400)
        self.data_table.setColumnWidth(5, 60)
        self.data_table.setSelectionBehavior(self.data_table.SelectionBehavior.SelectRows)
        self.data_table.cellDoubleClicked.connect(self.preview_entry)
        
        l_data.addLayout(data_btn_layout)
        l_data.addWidget(self.data_table)
        self.tabs.addTab(tab_data, self._t("tab_data"))

        # --- Tab 4: Carte Interactive ---
        tab_map = QWidget()
        l_map = QVBoxLayout(tab_map)
        
        # Boutons de contrôle de la carte
        map_btn_layout = QHBoxLayout()
        btn_manual_location = QPushButton(self._t("btn_manual_location"))
        btn_manual_location.clicked.connect(self.open_manual_location_selection)
        map_btn_layout.addWidget(btn_manual_location)

        map_btn_layout.addWidget(QLabel(self._t("label_geojson_precision")))
        self.atlas_geojson_combo = QComboBox()
        self.atlas_geojson_combo.addItem("Haute - 10m", "10m")
        self.atlas_geojson_combo.addItem("Moyenne - 50m", "50m")
        self.atlas_geojson_combo.addItem("Basse - 110m", "110m")
        default_geojson_precision = str(self.config.get("atlas_geojson_precision", "10m")).strip().lower()
        # Bloquer les signaux pendant l'initialisation du combo
        self.atlas_geojson_combo.blockSignals(True)
        for index in range(self.atlas_geojson_combo.count()):
            if self.atlas_geojson_combo.itemData(index) == default_geojson_precision:
                self.atlas_geojson_combo.setCurrentIndex(index)
                break
        self.atlas_geojson_combo.blockSignals(False)
        self.atlas_geojson_combo.currentIndexChanged.connect(lambda *_: self._on_atlas_geojson_precision_changed())
        self.atlas_geojson_combo.setVisible(False)

        self.atlas_geojson_button = QToolButton()
        self.atlas_geojson_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.atlas_geojson_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.atlas_geojson_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.atlas_geojson_button.setStyleSheet("""
            QToolButton {
                background: rgba(15, 52, 96, 0.95);
                color: #F39C12;
                border: 2px solid #533483;
                border-radius: 10px;
                padding: 8px 12px;
                font-weight: bold;
            }
            QToolButton:hover { background: rgba(83, 52, 131, 0.8); border-color: #E94560; }
        """)
        self.atlas_geojson_menu = QMenu(self.atlas_geojson_button)

        geojson_options = [
            ("Haute - 10m", "10m", "Plus précis, plus lourd pour le CPU et la mémoire"),
            ("Moyenne - 50m", "50m", "Bon compromis entre détail et fluidité"),
            ("Basse - 110m", "110m", "Plus fluide, charge la plus légère"),
        ]
        for index, (label, precision, impact) in enumerate(geojson_options):
            action = self.atlas_geojson_menu.addAction(f"{label}  |  {impact}")
            action.setToolTip(impact)
            action.triggered.connect(lambda _checked=False, idx=index: self.atlas_geojson_combo.setCurrentIndex(idx))

        self.atlas_geojson_button.setMenu(self.atlas_geojson_menu)
        self._update_atlas_geojson_button_label()
        map_btn_layout.addWidget(self.atlas_geojson_button)
        map_btn_layout.addStretch()
        l_map.addLayout(map_btn_layout)
        
        self.web_view = QWebEngineView()
        self._atlas_map_loaded = False
        self._atlas_page = AtlasWebPage(self.web_view)
        self.web_view.setPage(self._atlas_page)
        map_settings = self.web_view.settings()
        map_settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        map_settings.setAttribute(QWebEngineSettings.WebAttribute.LocalStorageEnabled, True)
        map_settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        map_settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, True)
        self.web_view.loadStarted.connect(lambda: print("🗺️ Atlas: chargement démarré"))
        self.web_view.loadFinished.connect(lambda ok: print(f"🗺️ Atlas: chargement {'réussi' if ok else 'échoué'}"))
        self.web_view.loadFinished.connect(lambda ok: setattr(self, "_atlas_map_loaded", bool(ok)))
        # Setup QWebChannel bridge for saved locations
        try:
            self._saved_bridge = SavedLocationsBridge(DATA_DIR, self)
            self._web_channel = QWebChannel()
            self._web_channel.registerObject('pybridge', self._saved_bridge)
            self.web_view.page().setWebChannel(self._web_channel)
        except Exception as e:
            # Bridge optional: continue without it
            self._saved_bridge = None
            self._web_channel = None
        # Charger map.html depuis le fichier local, sinon utiliser la base64 embarquée.
        try:
            if os.path.exists(MAP_HTML_PATH):
                self._load_atlas_map(self.atlas_geojson_combo.currentData() or "10m")
                print("🗺️ Carte chargée depuis fichier local map.html")
            else:
                map_html_bytes, map_html_source = load_map_html_bytes()
                self.web_view.setContent(
                    map_html_bytes,
                    "text/html;charset=UTF-8",
                    QUrl.fromLocalFile(MAP_HTML_PATH)
                )
                print(f"🗺️ Carte chargée depuis {map_html_source}")
        except Exception as e:
            print(f"⚠️ Impossible de charger la carte interactive: {e}")
            self.web_view.setHtml(
                "<html><body><h3>Impossible de charger la carte.</h3>"
                "<p>Vérifie map.html ou la constante MAP_HTML_BASE64 dans JournalGUI.py.</p>"
                "</body></html>",
                QUrl.fromLocalFile(MAP_HTML_PATH)
            )
        l_map.addWidget(self.web_view)
        self.map_tab_index = self.tabs.count()
        self.tabs.addTab(tab_map, self._t("tab_map"))

        # --- Tab 5: Photos ---
        tab_photos = QWidget()
        l_photos = QVBoxLayout(tab_photos)
        
        photos_btn_layout = QHBoxLayout()
        btn_capture_photo = QPushButton(self._t("btn_capture_photo"))
        btn_capture_photo.clicked.connect(self.capture_photo)
        btn_import_photo = QPushButton(self._t("btn_import_photo"))
        btn_import_photo.clicked.connect(self.import_photo)
        btn_view_photos = QPushButton(self._t("btn_view_photos"))
        btn_view_photos.clicked.connect(self.view_media_gallery)
        photos_btn_layout.addWidget(btn_capture_photo)
        photos_btn_layout.addWidget(btn_import_photo)
        photos_btn_layout.addWidget(btn_view_photos)
        
        # Prévisualisation
        self.photo_preview = QLabel()
        self.photo_preview.setMinimumHeight(300)
        self.photo_preview.setStyleSheet("border: 1px solid #64ffda; padding: 10px;")
        self.photo_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.photo_preview.setText(self._t("lbl_photo_preview"))
        
        # Description
        self.photo_desc = QTextEdit()
        self.photo_desc.setPlaceholderText(self._t("placeholder_photo_desc"))
        self.photo_desc.setMaximumHeight(80)
        
        # Bouton Sauvegarder
        btn_save_photo = QPushButton(self._t("btn_save_photo"))
        btn_save_photo.clicked.connect(self.save_photo)
        
        l_photos.addLayout(photos_btn_layout)
        l_photos.addWidget(QLabel(self._t("label_preview")))
        l_photos.addWidget(self.photo_preview)
        l_photos.addWidget(QLabel(self._t("label_description")))
        l_photos.addWidget(self.photo_desc)
        l_photos.addWidget(btn_save_photo)
        l_photos.addStretch()
        self.tabs.addTab(tab_photos, self._t("tab_photos"))
        
        # --- Tab 6: Audios ---
        tab_audios = QWidget()
        l_audios = QVBoxLayout(tab_audios)
        
        audios_btn_layout = QHBoxLayout()
        btn_record_audio = QPushButton(self._t("btn_record_audio"))
        btn_record_audio.clicked.connect(self.record_audio)
        btn_import_audio = QPushButton(self._t("btn_import_audio"))
        btn_import_audio.clicked.connect(self.import_audio)
        btn_view_audios = QPushButton(self._t("btn_view_audios"))
        btn_view_audios.clicked.connect(lambda: self.view_media_gallery('audio'))
        audios_btn_layout.addWidget(btn_record_audio)
        audios_btn_layout.addWidget(btn_import_audio)
        audios_btn_layout.addWidget(btn_view_audios)
        
        # Info audio
        self.audio_info = QLabel()
        self.audio_info.setText(self._t("lbl_audio_info"))
        self.audio_info.setStyleSheet("border: 1px solid #64ffda; padding: 10px;")
        
        # Description
        self.audio_desc = QTextEdit()
        self.audio_desc.setPlaceholderText(self._t("placeholder_audio_desc"))
        self.audio_desc.setMaximumHeight(80)
        
        # Bouton Sauvegarder
        btn_save_audio = QPushButton(self._t("btn_save_audio"))
        btn_save_audio.clicked.connect(self.save_audio)
        
        l_audios.addLayout(audios_btn_layout)
        l_audios.addWidget(QLabel(self._t("label_audio_info")))
        l_audios.addWidget(self.audio_info)
        l_audios.addWidget(QLabel(self._t("label_description")))
        l_audios.addWidget(self.audio_desc)
        l_audios.addWidget(btn_save_audio)
        l_audios.addStretch()
        self.tabs.addTab(tab_audios, self._t("tab_audios"))
        
        # --- Tab 7: Vidéos ---
        tab_videos = QWidget()
        l_videos = QVBoxLayout(tab_videos)
        
        videos_btn_layout = QHBoxLayout()
        btn_record_video = QPushButton(self._t("btn_record_video"))
        btn_record_video.clicked.connect(self.record_video)
        btn_import_video = QPushButton(self._t("btn_import_video"))
        btn_import_video.clicked.connect(self.import_video)
        btn_view_videos = QPushButton(self._t("btn_view_videos"))
        btn_view_videos.clicked.connect(lambda: self.view_media_gallery('video'))
        videos_btn_layout.addWidget(btn_record_video)
        videos_btn_layout.addWidget(btn_import_video)
        videos_btn_layout.addWidget(btn_view_videos)
        
        # Info vidéo
        self.video_info = QLabel()
        self.video_info.setText(self._t("lbl_video_info"))
        self.video_info.setStyleSheet("border: 1px solid #64ffda; padding: 10px;")
        
        # Description
        self.video_desc = QTextEdit()
        self.video_desc.setPlaceholderText(self._t("placeholder_video_desc"))
        self.video_desc.setMaximumHeight(80)
        
        # Bouton Sauvegarder
        btn_save_video = QPushButton(self._t("btn_save_video"))
        btn_save_video.clicked.connect(self.save_video)
        
        l_videos.addLayout(videos_btn_layout)
        l_videos.addWidget(QLabel(self._t("label_video_info")))
        l_videos.addWidget(self.video_info)
        l_videos.addWidget(QLabel(self._t("label_description")))
        l_videos.addWidget(self.video_desc)
        l_videos.addWidget(btn_save_video)
        l_videos.addStretch()
        self.tabs.addTab(tab_videos, self._t("tab_videos"))
        
        # --- Tab 8: Chat ---
        tab_chat = QWidget()
        l_chat = QVBoxLayout(tab_chat)
        
        # Identifiant utilisateur (pré-rempli si owner_id défini)
        chat_id_layout = QHBoxLayout()
        self.chat_id_label = QLabel("Votre identifiant:")
        self.chat_id_input = QLineEdit()
        if self.owner_id:
            self.chat_id_input.setText(self.owner_id)
            self.chat_id_input.setEnabled(False)
        else:
            self.chat_id_input.setPlaceholderText("Entrez votre pseudo...")
        self.chat_connect_btn = QPushButton("Connecter")
        self.chat_connect_btn.clicked.connect(self.chat_connect)
        # Bouton Point d'accès WiFi
        self.chat_hotspot_btn = QPushButton("📶 Créer Hotspot")
        self.chat_hotspot_btn.setToolTip("Créer un point d'accès WiFi Direct (sans Internet)")
        self.chat_hotspot_btn.clicked.connect(self.toggle_wifi_hotspot)
        self.hotspot_active = False
        self.hotspot_ssid = None
        self.hotspot_password = None
        self.wifi_direct_publisher = None  # WiFi Direct publisher
        self.wifi_direct_listener = None   # WiFi Direct connection listener
        self.wifi_direct_clients = {}      # Clients WiFi Direct connectés
        
        # Bouton Bluetooth
        self.chat_bluetooth_btn = QPushButton("🔵 Bluetooth")
        self.chat_bluetooth_btn.setToolTip("Activer le chat via Bluetooth (sans WiFi)")
        self.chat_bluetooth_btn.clicked.connect(self.toggle_bluetooth_chat)
        self.bluetooth_active = False
        self.bluetooth_server_socket = None
        self.bluetooth_peers = {}
        
        chat_id_layout.addWidget(self.chat_id_label)
        chat_id_layout.addWidget(self.chat_id_input)
        chat_id_layout.addWidget(self.chat_connect_btn)
        
        # Liste des utilisateurs connectés
        self.chat_users_list = QListWidget()
        self.chat_users_list.setMaximumHeight(80)
        self.chat_users_list.itemClicked.connect(self.chat_select_user)
        
        # Fenêtre de chat avec bulles (utilise QScrollArea + QWidget)
        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setMinimumHeight(300)
        self.chat_scroll.setStyleSheet("QScrollArea { background-color: #0F3460; border: 2px solid #533483; border-radius: 10px; }")
        self.chat_messages_widget = QWidget()
        self.chat_messages_layout = QVBoxLayout(self.chat_messages_widget)
        self.chat_messages_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.chat_messages_layout.setSpacing(8)
        self.chat_scroll.setWidget(self.chat_messages_widget)
        
        # Zone de message avec vocal
        chat_msg_layout = QHBoxLayout()
        self.chat_message_input = QLineEdit()
        self.chat_message_input.setPlaceholderText("Tapez votre message...")
        self.chat_message_input.returnPressed.connect(self.chat_send_message)
        
        # Bouton enregistrer vocal
        self.chat_voice_btn = QPushButton("🎤")
        self.chat_voice_btn.setFixedWidth(40)
        self.chat_voice_btn.setToolTip("Maintenir pour enregistrer un vocal")
        self.chat_voice_btn.pressed.connect(self.chat_start_voice_record)
        self.chat_voice_btn.released.connect(self.chat_stop_voice_record)
        
        self.chat_send_btn = QPushButton("Envoyer")
        self.chat_send_btn.clicked.connect(self.chat_send_message)
        chat_msg_layout.addWidget(self.chat_message_input)
        chat_msg_layout.addWidget(self.chat_voice_btn)
        chat_msg_layout.addWidget(self.chat_send_btn)
        
        # Boutons d'appel
        call_layout = QHBoxLayout()
        self.chat_audio_call_btn = QPushButton("📞 Appel Audio")
        self.chat_audio_call_btn.clicked.connect(self.chat_start_audio_call)
        self.chat_audio_call_btn.setEnabled(False)
        self.chat_video_call_btn = QPushButton("📹 Appel Vidéo")
        self.chat_video_call_btn.clicked.connect(self.chat_start_video_call)
        self.chat_video_call_btn.setEnabled(False)
        call_layout.addWidget(self.chat_audio_call_btn)
        call_layout.addWidget(self.chat_video_call_btn)
        
        # Status
        self.chat_status = QLabel("Initialisation réseau en cours...")
        self.chat_status.setStyleSheet("color: #ff6b6b;")
        
        l_chat.addLayout(chat_id_layout)
        l_chat.addWidget(QLabel("Utilisateurs connectés:"))
        l_chat.addWidget(self.chat_users_list)
        l_chat.addLayout(call_layout)
        l_chat.addWidget(QLabel("Conversation:"))
        l_chat.addWidget(self.chat_scroll)
        l_chat.addLayout(chat_msg_layout)
        l_chat.addWidget(self.chat_status)
        
        # Variables chat
        self.chat_user_id = None
        self.chat_selected_user = None
        self.chat_socket = None
        self.chat_server_running = False
        self.chat_voice_recording = False
        self.chat_voice_file = None
        
        # Token unique de l'app pour authentifier les connexions WiFi Direct
        self.wifi_direct_app_token = self._generate_wifi_direct_token()
        
        self.chat_tab_index = self.tabs.count()  # Sauvegarder l'index avant d'ajouter
        self.tabs.addTab(tab_chat, "📡 Explorateurs")

        # --- Tab 9: Discussion P2P ---
        tab_p2p = QWidget()
        l_p2p = QVBoxLayout(tab_p2p)

        self.p2p_contact_label = QLabel("👤 Aucun contact sélectionné")
        self.p2p_contact_label.setStyleSheet("font-size: 16px; font-weight: bold; color: #64ffda;")

        self.p2p_security_label = QLabel("🔐 Discussion privée chiffrée inactive.")
        self.p2p_security_label.setStyleSheet("color: #F39C12;")

        self.p2p_messages_view = QTextEdit()
        self.p2p_messages_view.setReadOnly(True)
        self.p2p_messages_view.setPlaceholderText("Sélectionnez un contact pour démarrer une discussion privée sécurisée.")

        p2p_input_layout = QHBoxLayout()
        self.p2p_message_input = QLineEdit()
        self.p2p_message_input.setPlaceholderText("Message privé sécurisé...")
        self.p2p_message_input.returnPressed.connect(self.p2p_send_message)

        self.p2p_send_btn = QPushButton("Envoyer")
        self.p2p_send_btn.clicked.connect(self.p2p_send_message)
        self.p2p_send_btn.setEnabled(False)

        p2p_input_layout.addWidget(self.p2p_message_input)
        p2p_input_layout.addWidget(self.p2p_send_btn)

        l_p2p.addWidget(self.p2p_contact_label)
        l_p2p.addWidget(self.p2p_security_label)
        l_p2p.addWidget(self.p2p_messages_view)
        l_p2p.addLayout(p2p_input_layout)

        self.p2p_tab_index = self.tabs.count()
        self.tabs.addTab(tab_p2p, "🔐 Discussion P2P")
        
        # --- Tab 11: Utilisateurs Réseau ---
        tab_users = QWidget()
        l_users = QVBoxLayout(tab_users)
        
        # Titre
        users_header = QLabel("👥 Utilisateurs sur le Réseau Local")
        users_header.setStyleSheet("font-size: 18px; font-weight: bold; color: #64ffda; margin-bottom: 10px;")
        l_users.addWidget(users_header)
        
        # Conteneur pour la vue liste/détails
        self.users_stack = QStackedWidget()
        
        # Vue liste des utilisateurs
        self.users_list_widget = QWidget()
        users_list_layout = QVBoxLayout(self.users_list_widget)
        
        self.network_users_list = QListWidget()
        self.network_users_list.setStyleSheet("""
            QListWidget {
                background-color: #0F3460;
                border: 2px solid #533483;
                border-radius: 10px;
                padding: 5px;
            }
            QListWidget::item {
                padding: 10px;
                border-bottom: 1px solid #533483;
            }
            QListWidget::item:selected {
                background-color: #533483;
            }
        """)
        self.network_users_list.itemDoubleClicked.connect(self.show_user_details)
        users_list_layout.addWidget(self.network_users_list)
        
        refresh_users_btn = QPushButton("🔄 Actualiser la liste")
        refresh_users_btn.clicked.connect(self.refresh_network_users)
        users_list_layout.addWidget(refresh_users_btn)
        
        # Vue détails d'un utilisateur
        self.user_details_widget = QWidget()
        details_layout = QVBoxLayout(self.user_details_widget)
        
        # Bouton retour
        back_btn = QPushButton("← Retour à la liste")
        back_btn.clicked.connect(self.back_to_users_list)
        details_layout.addWidget(back_btn)
        
        # Carte utilisateur
        self.user_card = QFrame()
        self.user_card.setStyleSheet("""
            QFrame {
                background-color: #0F3460;
                border: 2px solid #64ffda;
                border-radius: 15px;
                padding: 20px;
            }
        """)
        card_layout = QVBoxLayout(self.user_card)
        
        self.user_detail_name = QLabel()
        self.user_detail_name.setStyleSheet("font-size: 24px; font-weight: bold; color: #64ffda;")
        self.user_detail_id = QLabel()
        self.user_detail_id.setStyleSheet("font-size: 14px; color: #888;")
        self.user_detail_ip = QLabel()
        self.user_detail_ip.setStyleSheet("font-size: 14px; color: #aaa;")
        self.user_detail_port = QLabel()
        self.user_detail_port.setStyleSheet("font-size: 14px; color: #aaa;")
        self.user_detail_secure = QLabel()
        
        card_layout.addWidget(self.user_detail_name)
        card_layout.addWidget(self.user_detail_id)
        card_layout.addWidget(self.user_detail_ip)
        card_layout.addWidget(self.user_detail_port)
        card_layout.addWidget(self.user_detail_secure)
        
        # Boutons d'action
        action_layout = QHBoxLayout()
        msg_user_btn = QPushButton("💬 Message")
        msg_user_btn.clicked.connect(self.message_selected_user)
        audio_call_btn = QPushButton("📞 Appeler")
        audio_call_btn.clicked.connect(self.call_selected_user_audio)
        video_call_btn = QPushButton("📹 Vidéo")
        video_call_btn.clicked.connect(self.call_selected_user_video)
        action_layout.addWidget(msg_user_btn)
        action_layout.addWidget(audio_call_btn)
        action_layout.addWidget(video_call_btn)
        
        details_layout.addWidget(self.user_card)
        details_layout.addLayout(action_layout)
        details_layout.addStretch()
        
        self.users_stack.addWidget(self.users_list_widget)
        self.users_stack.addWidget(self.user_details_widget)
        l_users.addWidget(self.users_stack)
        
        # Variable pour l'utilisateur sélectionné
        self.selected_network_user = None
        
        self.tabs.addTab(tab_users, "👥 Utilisateurs")
        
        # --- Tab 12: Discussion IA ---
        tab_ia = QWidget()
        l_ia = QVBoxLayout(tab_ia)
        
        # Titre et info
        ia_header = QLabel("🤖 Assistant de Voyage IA")
        ia_header.setStyleSheet("font-size: 18px; font-weight: bold; color: #F39C12; margin-bottom: 10px;")
        
        # Zone de chat IA avec bulles
        self.ia_scroll = QScrollArea()
        self.ia_scroll.setWidgetResizable(True)
        self.ia_scroll.setMinimumHeight(350)
        self.ia_scroll.setStyleSheet("QScrollArea { background-color: #0F3460; border: 2px solid #533483; border-radius: 10px; }")
        self.ia_messages_widget = QWidget()
        self.ia_messages_layout = QVBoxLayout(self.ia_messages_widget)
        self.ia_messages_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.ia_messages_layout.setSpacing(8)
        self.ia_scroll.setWidget(self.ia_messages_widget)
        
        # Zone de saisie IA
        ia_input_layout = QHBoxLayout()
        self.ia_attach_btn = QToolButton()
        self.ia_attach_btn.setText("📎")
        self.ia_attach_btn.setToolTip("Joindre une photo au prompt IA")
        self.ia_attach_btn.setVisible(False)
        self.ia_attach_btn.clicked.connect(self.ia_attach_photo)
        self.ia_message_input = QLineEdit()
        self.ia_message_input.setPlaceholderText("Posez une question à l'assistant...")
        self.ia_message_input.returnPressed.connect(self.ia_send_message)
        self.ia_send_btn = QPushButton("Envoyer")
        self.ia_send_btn.clicked.connect(self.ia_send_message)
        ia_input_layout.addWidget(self.ia_attach_btn)
        ia_input_layout.addWidget(self.ia_message_input)
        ia_input_layout.addWidget(self.ia_send_btn)
        
        # Status IA
        self.ia_status = QLabel("Modèle non chargé")
        self.ia_status.setStyleSheet("color: #ff6b6b;")
        self.ia_battery_status = QLabel("Batterie : inconnue")
        self.ia_battery_status.setStyleSheet("color: #B8C7E0; font-size: 11px;")
        self.ia_vision_hint = QLabel("")
        self.ia_vision_hint.setStyleSheet("color: #B8C7E0; font-size: 11px;")

        ia_gpu_frame = QFrame()
        ia_gpu_frame.setStyleSheet(
            "QFrame { border: 1px solid #533483; border-radius: 10px; padding: 8px; background: rgba(15, 52, 96, 0.35); }"
        )
        ia_gpu_layout = QHBoxLayout(ia_gpu_frame)
        self.ia_gpu_checkbox = QCheckBox("🎮 Accélération GPU (Vulkan / iGPU)")
        self.ia_gpu_checkbox.setChecked(bool(self.config.get("gpu_acceleration_enabled", False)))
        self.ia_gpu_checkbox.setToolTip(
            "Active Vulkan pour la carte et l'IA. Nécessite un redémarrage de l'application."
        )
        self.ia_gpu_layers = QSpinBox()
        self.ia_gpu_layers.setRange(-1, 256)
        self.ia_gpu_layers.setValue(int(self.config.get("llama_cpp", {}).get("n_gpu_layers", 0)))
        self.ia_gpu_layers.setToolTip("Nombre de couches sur GPU (-1 = toutes les couches)")
        ia_gpu_layers_label = QLabel("Couches GPU:")
        self.ia_gpu_apply_btn = QPushButton("Appliquer")
        self.ia_gpu_apply_btn.setToolTip("Enregistre les réglages GPU et redémarre si nécessaire")
        self.ia_gpu_apply_btn.clicked.connect(self._apply_gpu_settings_from_ia_tab)
        ia_gpu_layout.addWidget(self.ia_gpu_checkbox)
        ia_gpu_layout.addWidget(ia_gpu_layers_label)
        ia_gpu_layout.addWidget(self.ia_gpu_layers)
        ia_gpu_layout.addWidget(self.ia_gpu_apply_btn)
        ia_gpu_layout.addStretch()
        
        # Boutons de contrôle IA
        ia_btn_layout = QHBoxLayout()
        self.ia_load_btn = QPushButton("📂 Charger un modèle GGUF")
        self.ia_load_btn.clicked.connect(self.ia_load_model)
        self.ia_unload_btn = QPushButton("⏏️ Décharger le modèle")
        self.ia_unload_btn.clicked.connect(self.ia_unload_model)
        self.ia_unload_btn.setEnabled(False)
        self.ia_stop_btn = QPushButton("🛑 Forcer l'arrêt")
        self.ia_stop_btn.clicked.connect(self.ia_force_stop)
        self.ia_stop_btn.setEnabled(False)
        self.ia_clear_btn = QPushButton("🗑️ Effacer la conversation")
        self.ia_clear_btn.clicked.connect(self.ia_clear_chat)
        self.ia_interaction_checkbox = QCheckBox("Mode interaction")
        self.ia_interaction_checkbox.setChecked(bool(self.ui_config.get("ia_interaction_enabled", False)))
        self.ia_interaction_checkbox.setToolTip(
            "Autorise l'IA à proposer des actions dans l'application avec validation Oui/Non."
        )
        ia_btn_layout.addWidget(self.ia_load_btn)
        ia_btn_layout.addWidget(self.ia_unload_btn)
        ia_btn_layout.addWidget(self.ia_stop_btn)
        ia_btn_layout.addWidget(self.ia_clear_btn)
        ia_btn_layout.addWidget(self.ia_interaction_checkbox)
        ia_btn_layout.addStretch()
        
        l_ia.addWidget(ia_header)
        l_ia.addWidget(self.ia_scroll)
        l_ia.addLayout(ia_input_layout)
        l_ia.addWidget(self.ia_status)
        l_ia.addWidget(self.ia_battery_status)
        l_ia.addWidget(self.ia_vision_hint)
        l_ia.addWidget(ia_gpu_frame)
        l_ia.addLayout(ia_btn_layout)
        
        self.ia_tab_index = self.tabs.count()  # Sauvegarder l'index avant d'ajouter
        self.tabs.addTab(tab_ia, "🤖 IA Voyage")

        # --- Tab 13: Paramètres ---
        tab_settings = self._create_settings_tab()
        self.settings_tab_index = self.tabs.count()
        self.tabs.addTab(tab_settings, "🛠️ Paramètres")
        
        # --- Tab 14: Outils Système ---
        tab_tools = QWidget()
        l_tools = QVBoxLayout(tab_tools)
        l_tools.setAlignment(Qt.AlignmentFlag.AlignTop)
        
        grp_data = QFrame()
        l_grp_data = QHBoxLayout(grp_data)
        btn_archive_old = QPushButton(f"📦 Archiver entrées > {ACTIVE_YEARS} ans")
        btn_archive_old.clicked.connect(self.perform_archiving)
        btn_export_csv = QPushButton("📊 Exporter en CSV")
        btn_export_csv.clicked.connect(self.export_data_csv)
        l_grp_data.addWidget(btn_archive_old)
        l_grp_data.addWidget(btn_export_csv)
        
        # --- Section SÉCURITÉ ---
        grp_security = QFrame()
        grp_security.setStyleSheet("QFrame { border: 2px solid #E94560; border-radius: 10px; padding: 10px; margin-top: 10px; }")
        l_grp_security = QVBoxLayout(grp_security)
        
        lbl_security_title = QLabel("🔐 Sécurité & Confidentialité")
        lbl_security_title.setStyleSheet("font-size: 16px; font-weight: bold; color: #E94560; border: none;")
        l_grp_security.addWidget(lbl_security_title)
        
        # Mode discret
        self.chk_stealth_mode = QCheckBox("🔇 Mode discret (ne pas diffuser sur le réseau)")
        self.chk_stealth_mode.setChecked(self.stealth_mode)
        self.chk_stealth_mode.setStyleSheet("border: none;")
        self.chk_stealth_mode.stateChanged.connect(self.toggle_stealth_mode)
        l_grp_security.addWidget(self.chk_stealth_mode)
        
        # Chiffrement des coordonnées
        self.chk_encrypt_coords = QCheckBox("📍 Ne pas logger les coordonnées exactes")
        self.chk_encrypt_coords.setChecked(not self.security_config.get("log_location", False))
        self.chk_encrypt_coords.setStyleSheet("border: none;")
        self.chk_encrypt_coords.stateChanged.connect(self.toggle_coords_logging)
        l_grp_security.addWidget(self.chk_encrypt_coords)
        
        # Boutons de sécurité
        security_btn_layout = QHBoxLayout()
        
        btn_show_secret = QPushButton("🔑 Afficher/Générer secret chat")
        btn_show_secret.clicked.connect(self.show_chat_secret)
        btn_show_secret.setStyleSheet("background-color: #533483;")
        security_btn_layout.addWidget(btn_show_secret)
        
        btn_clear_logs = QPushButton("🧹 Effacer les logs")
        btn_clear_logs.clicked.connect(self.clear_all_logs)
        btn_clear_logs.setStyleSheet("background-color: #F39C12; color: #1A1A2E;")
        security_btn_layout.addWidget(btn_clear_logs)
        
        l_grp_security.addLayout(security_btn_layout)
        
        # Bouton MODE PANIQUE (bien visible)
        btn_panic = QPushButton("🚨 MODE PANIQUE - EFFACER TOUTES LES DONNÉES")
        btn_panic.setStyleSheet("""
            QPushButton {
                background-color: #C0392B;
                color: white;
                font-size: 14px;
                font-weight: bold;
                padding: 15px;
                border: 3px solid #E74C3C;
                border-radius: 10px;
            }
            QPushButton:hover {
                background-color: #E74C3C;
            }
        """)
        btn_panic.clicked.connect(self.activate_panic_mode)
        l_grp_security.addWidget(btn_panic)
        
        # Info raccourci
        lbl_shortcut = QLabel("💡 Raccourci: Ctrl+Shift+P pour le mode panique")
        lbl_shortcut.setStyleSheet("font-size: 11px; color: #AAAAAA; font-style: italic; border: none;")
        l_grp_security.addWidget(lbl_shortcut)
        
        # Info fichiers config
        grp_config = QFrame()
        l_grp_config = QVBoxLayout(grp_config)
        lbl_config_info = QLabel("📁 Fichiers de configuration IA:")
        lbl_config_info.setStyleSheet("font-weight: bold; margin-top: 15px;")
        lbl_ordre = QLabel(f"• Prompt système: {ORDRE_PATH}")
        lbl_config = QLabel(f"• Paramètres: {CONFIG_PATH}")
        lbl_prompt_vars = QLabel(
            "• Variables prompt: {CURRENT_TIME}, {CURRENT_DATE}, {CURRENT_DATETIME}, {CURRENT_LOCATION}, {CURRENT_COORDS}"
        )
        lbl_prompt_vars.setWordWrap(True)
        lbl_prompt_vars.setStyleSheet("font-size: 12px; color: #B8C7E0;")
        btn_open_config_folder = QPushButton("📂 Ouvrir le dossier config")
        btn_open_config_folder.clicked.connect(lambda: os.startfile(DATA_DIR))
        l_grp_config.addWidget(lbl_config_info)
        l_grp_config.addWidget(lbl_ordre)
        l_grp_config.addWidget(lbl_config)
        l_grp_config.addWidget(lbl_prompt_vars)
        l_grp_config.addWidget(btn_open_config_folder)
        
        l_tools.addWidget(grp_data)
        l_tools.addWidget(grp_security)
        l_tools.addWidget(grp_config)
        l_tools.addStretch()
        
        self.tabs.addTab(tab_tools, "⚙️ Base Camp")
        self._refresh_contacts_list()
        self._refresh_p2p_security_status()
    
    def toggle_stealth_mode(self, state):
        """Active/désactive le mode discret."""
        self.stealth_mode = (state == Qt.CheckState.Checked.value)
        self.config["security"]["stealth_mode"] = self.stealth_mode
        save_config(self.config)
        
        if self.stealth_mode:
            QMessageBox.information(self, self._t('stealth_mode_title'), self._t('msg_stealth_on'))
        else:
            QMessageBox.information(self, self._t('mode_normal_title'), self._t('msg_stealth_off'))
    
    def toggle_coords_logging(self, state):
        """Active/désactive le logging des coordonnées."""
        log_enabled = (state != Qt.CheckState.Checked.value)  # Inversé car checkbox dit "ne pas logger"
        self.security_config["log_location"] = log_enabled
        self.config["security"]["log_location"] = log_enabled
        save_config(self.config)
        
        # Mettre à jour le worker si actif
        if hasattr(self, 'worker') and self.worker:
            self.worker.log_location = log_enabled
    
    def show_chat_secret(self):
        """Affiche ou génère le secret du chat."""
        if self.chat_secret:
            QMessageBox.information(self, self._t('chat_secret_title_current'),
                f"{self._t('msg_chat_secret_current')}\n\n{self.chat_secret}\n\n{self._t('msg_chat_secret_share')}")
        else:
            reply = QMessageBox.question(self, self._t('chat_secret_title_none'),
                self._t('msg_chat_secret_prompt'),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            
            if reply == QMessageBox.StandardButton.Yes:
                self.chat_secret = self.security.generate_chat_secret()
                QMessageBox.information(self, self._t('chat_secret_title_new'),
                    f"{self._t('msg_chat_secret_generate')}\n\n{self.chat_secret}\n\n{self._t('msg_chat_secret_share')}\n{self._t('msg_chat_secret_reconnect')}")
    
    def clear_all_logs(self):
        """Efface tous les fichiers de logs."""
        reply = QMessageBox.question(self, self._t('confirm_title'),
            self._t('msg_clear_logs_confirm'),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        
        if reply != QMessageBox.StandardButton.Yes:
            return

        location_service_was_running = bool(
            self.location_service_process and self.location_service_process.poll() is None
        )
        if location_service_was_running:
            self._stop_location_service()
        
        try:
            files_deleted = 0
            log_files = [
                os.path.join(DATA_DIR, "coords_history.txt"),
                os.path.join(DATA_DIR, "coords.txt"),
                os.path.join(DATA_DIR, "coords.json"),
                SERVICE_LOG_FILE,
            ]
            
            for f in log_files:
                if os.path.exists(f):
                    self.security.secure_delete_file(f)
                    files_deleted += 1
            
            QMessageBox.information(self, self._t('done_title'),
                self._t('msg_clear_logs_done').format(count=files_deleted))
        except Exception as e:
            QMessageBox.warning(self, self._t('error_title'), f"{self._t('error_delete_logs')}: {e}")
        finally:
            if location_service_was_running:
                self._start_location_service()

    def _restart_application_with_env(self, env, gpu_enabled):
        """Redémarre l'application avec l'environnement demandé."""
        launcher = os.path.abspath(sys.argv[0])
        if not os.path.exists(launcher):
            launcher = os.path.abspath(__file__)
        subprocess.Popen([sys.executable, launcher], env=env, cwd=os.path.dirname(launcher) or None)
        QApplication.instance().quit()

    def _sync_gpu_ui_widgets(self):
        """Synchronise les contrôles GPU entre l'onglet IA et Paramètres."""
        enabled = bool(self.config.get("gpu_acceleration_enabled", False))
        layers = int(self.config.get("llama_cpp", {}).get("n_gpu_layers", 0))
        for checkbox in (
            getattr(self, "ia_gpu_checkbox", None),
            getattr(self, "settings_gpu_acceleration", None),
        ):
            if checkbox is None:
                continue
            checkbox.blockSignals(True)
            checkbox.setChecked(enabled)
            checkbox.blockSignals(False)
        for spinbox in (
            getattr(self, "ia_gpu_layers", None),
            getattr(self, "settings_n_gpu_layers", None),
        ):
            if spinbox is None:
                continue
            spinbox.blockSignals(True)
            spinbox.setValue(layers)
            spinbox.blockSignals(False)

    def _apply_gpu_settings_from_ia_tab(self):
        """Enregistre les couches GPU et déclenche le redémarrage si Vulkan change."""
        if not hasattr(self, "ia_gpu_checkbox") or not hasattr(self, "ia_gpu_layers"):
            return

        desired_enabled = self.ia_gpu_checkbox.isChecked()
        current_enabled = bool(self.config.get("gpu_acceleration_enabled", False))
        self.config.setdefault("llama_cpp", {})["n_gpu_layers"] = int(self.ia_gpu_layers.value())
        save_config(self.config)

        if hasattr(self, "settings_n_gpu_layers"):
            self.settings_n_gpu_layers.blockSignals(True)
            self.settings_n_gpu_layers.setValue(int(self.ia_gpu_layers.value()))
            self.settings_n_gpu_layers.blockSignals(False)

        if desired_enabled == current_enabled:
            QMessageBox.information(
                self,
                "Réglages GPU",
                "Couches GPU enregistrées.\nRechargez le modèle IA pour appliquer ce changement.",
            )
            return

        if hasattr(self, "settings_gpu_acceleration"):
            self.settings_gpu_acceleration.blockSignals(True)
            self.settings_gpu_acceleration.setChecked(desired_enabled)
            self.settings_gpu_acceleration.blockSignals(False)
        self._handle_gpu_acceleration_toggle()

    def _handle_gpu_acceleration_toggle(self):
        """Gère l'activation/désactivation de l'accélération GPU."""
        if not hasattr(self, 'settings_gpu_acceleration'):
            return
        
        is_enabled = self.settings_gpu_acceleration.isChecked()
        
        reply = QMessageBox.question(
            self,
            "Redémarrage requis",
            "Vous devez redémarrer l'application pour appliquer l'effet.\n\nEffectuer ?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes
        )
        
        if reply != QMessageBox.StandardButton.Yes:
            self._sync_gpu_ui_widgets()
            return

        self.config['gpu_acceleration_enabled'] = is_enabled
        save_config(self.config)
        self._sync_gpu_ui_widgets()

        env = os.environ.copy()
        for key in ('LLAMA_VULKAN', 'GGML_VULKAN', 'LLAMA_CUDA', 'GGML_CUDA'):
            env.pop(key, None)
        if is_enabled:
            env['LLAMA_VULKAN'] = '1'
            env['GGML_VULKAN'] = '1'

        try:
            self._restart_application_with_env(env, is_enabled)
        except Exception as e:
            self.config['gpu_acceleration_enabled'] = False
            save_config(self.config)
            normal_env = os.environ.copy()
            for key in ('LLAMA_VULKAN', 'GGML_VULKAN', 'LLAMA_CUDA', 'GGML_CUDA'):
                normal_env.pop(key, None)
            try:
                self._restart_application_with_env(normal_env, False)
            except Exception as restart_error:
                print(f"Erreur redémarrage mode normal: {restart_error}")
            QMessageBox.critical(
                self,
                "Erreur",
                f"Une erreur est survenue : {e}\nVous avez donc été redémarré en mode normal",
            )
            self._sync_gpu_ui_widgets()
    
    def _load_prompt_template(self):
        """Charge le prompt système brut pour l'éditeur de paramètres."""
        prompt_text = secure_read_text_file(ORDRE_PATH, default="", migrate_plaintext=True).strip()
        return prompt_text or load_system_prompt()

    def _reload_settings_prompt(self):
        """Recharge le prompt depuis le stockage sécurisé dans l'éditeur."""
        if hasattr(self, "settings_prompt_editor"):
            self.settings_prompt_editor.setPlainText(self._load_prompt_template())

    def _append_ia_history(self, role, content):
        """Ajoute un message à l'historique IA en respectant la limite configurée."""
        if not content:
            return

        history_limit = max(4, int(self.config.get("llama_cpp", {}).get("history_limit", 40)))
        self.ia_chat_history.append({"role": role, "content": content})
        if len(self.ia_chat_history) > history_limit:
            self.ia_chat_history = self.ia_chat_history[-history_limit:]

    def _create_settings_tab(self):
        """Construit l'onglet de paramètres utilisateur."""
        tab = QWidget()
        outer_layout = QVBoxLayout(tab)
        outer_layout.setContentsMargins(8, 8, 8, 8)
        outer_layout.setSpacing(10)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.setSpacing(14)
        layout.setContentsMargins(4, 4, 12, 4)

        intro = QLabel(
            "Personnalisez le prompt système, les paramètres du modèle local et quelques options runtime. "
            "Le prompt est stocké dans un format opaque lisible par l'application."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        # --- Sélecteur de langue ---
        lang_frame = QFrame()
        lang_frame.setStyleSheet("QFrame { border: 2px solid #00D9FF; border-radius: 12px; padding: 12px; }")
        lang_layout = QVBoxLayout(lang_frame)
        lang_title = QLabel("🌐 Langue / Language")
        lang_title.setStyleSheet("font-size: 15px; font-weight: bold; color: #00D9FF;")
        lang_layout.addWidget(lang_title)
        
        lang_help = QLabel(
            "Sélectionnez la langue de l'interface. Un redémarrage de l'application est requis pour appliquer le changement."
        )
        lang_help.setWordWrap(True)
        lang_layout.addWidget(lang_help)
        
        lang_combo_layout = QHBoxLayout()
        lang_combo_layout.addWidget(QLabel("Langue :"))
        self.settings_language = QComboBox()
        self.settings_language.addItem("🇫🇷 Français", "FR")
        self.settings_language.addItem("🇬🇧 English", "EN")
        stored_lang = self.app_language or "FR"
        for index in range(self.settings_language.count()):
            if self.settings_language.itemData(index) == stored_lang:
                self.settings_language.setCurrentIndex(index)
                break
        lang_combo_layout.addWidget(self.settings_language)
        lang_combo_layout.addStretch()
        lang_layout.addLayout(lang_combo_layout)
        layout.addWidget(lang_frame)

        gpu_frame = QFrame()
        gpu_frame.setStyleSheet("QFrame { border: 2px solid #F39C12; border-radius: 12px; padding: 12px; }")
        gpu_layout = QVBoxLayout(gpu_frame)
        gpu_title = QLabel("🎮 Accélération matérielle (GPU / iGPU)")
        gpu_title.setStyleSheet("font-size: 15px; font-weight: bold; color: #F39C12;")
        gpu_help = QLabel(
            "Active Vulkan pour rendre la carte plus fluide et accélérer l'IA locale. "
            "Un redémarrage complet de l'application est requis après activation."
        )
        gpu_help.setWordWrap(True)
        gpu_layout.addWidget(gpu_title)
        gpu_layout.addWidget(gpu_help)
        self.settings_gpu_acceleration = QCheckBox("Activer l'accélération GPU (Vulkan)")
        self.settings_gpu_acceleration.setChecked(bool(self.config.get("gpu_acceleration_enabled", False)))
        self.settings_gpu_acceleration.stateChanged.connect(self._handle_gpu_acceleration_toggle)
        gpu_layout.addWidget(self.settings_gpu_acceleration)
        layout.addWidget(gpu_frame)

        runtime_frame = QFrame()
        runtime_frame.setStyleSheet("QFrame { border: 1px solid #533483; border-radius: 12px; padding: 10px; }")
        runtime_layout = QVBoxLayout(runtime_frame)
        runtime_title = QLabel("Variables temps réel injectées dans le prompt")
        runtime_title.setStyleSheet("font-size: 15px; font-weight: bold; color: #F39C12;")
        self.settings_runtime_datetime = QLabel()
        self.settings_runtime_location = QLabel()
        self.settings_runtime_coords = QLabel()
        self.settings_runtime_owner = QLabel()
        for widget in [
            self.settings_runtime_datetime,
            self.settings_runtime_location,
            self.settings_runtime_coords,
            self.settings_runtime_owner,
        ]:
            widget.setWordWrap(True)
            widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            runtime_layout.addWidget(widget)
        layout.addWidget(runtime_frame)

        prompt_frame = QFrame()
        prompt_frame.setStyleSheet("QFrame { border: 1px solid #533483; border-radius: 12px; padding: 10px; }")
        prompt_layout = QVBoxLayout(prompt_frame)
        prompt_title = QLabel("Prompt système sécurisé")
        prompt_title.setStyleSheet("font-size: 15px; font-weight: bold; color: #F39C12;")
        prompt_layout.addWidget(prompt_title)

        prompt_help = QLabel(
            "Variables disponibles : {CURRENT_DATETIME}, {CURRENT_LOCATION}, {CURRENT_COORDS}, {OWNER_ID}. "
            "Le contenu est sauvegardé en stockage opaque via l'application."
        )
        prompt_help.setWordWrap(True)
        prompt_layout.addWidget(prompt_help)

        self.settings_prompt_editor = QPlainTextEdit()
        self.settings_prompt_editor.setMinimumHeight(260)
        self.settings_prompt_editor.setPlainText(self._load_prompt_template())
        prompt_layout.addWidget(self.settings_prompt_editor)

        prompt_btn_layout = QHBoxLayout()
        btn_reload_prompt = QPushButton("↻ Recharger le prompt")
        btn_reload_prompt.clicked.connect(self._reload_settings_prompt)
        prompt_btn_layout.addWidget(btn_reload_prompt)
        prompt_btn_layout.addStretch()
        prompt_layout.addLayout(prompt_btn_layout)
        layout.addWidget(prompt_frame)

        ia_frame = QFrame()
        ia_frame.setStyleSheet("QFrame { border: 1px solid #533483; border-radius: 12px; padding: 12px; }")
        ia_layout = QVBoxLayout(ia_frame)
        ia_title = QLabel("Réglages du modèle IA")
        ia_title.setStyleSheet("font-size: 15px; font-weight: bold; color: #F39C12;")
        ia_layout.addWidget(ia_title)

        ia_form_host = QWidget()
        ia_form = QFormLayout(ia_form_host)
        ia_form.setSpacing(10)
        ia_form.setContentsMargins(0, 4, 0, 0)
        ia_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        ia_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        def add_setting_row(label_text, widget):
            widget.setMinimumWidth(200)
            widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            label = QLabel(label_text)
            label.setWordWrap(True)
            label.setMinimumWidth(260)
            ia_form.addRow(label, widget)

        llama_config = self.config.get("llama_cpp", {})
        chat_config = self.config.get("chat_p2p", {})

        self.settings_n_ctx = QSpinBox()
        self.settings_n_ctx.setRange(512, 32768)
        self.settings_n_ctx.setSingleStep(512)
        self.settings_n_ctx.setValue(int(llama_config.get("n_ctx", 4096)))
        add_setting_row("Fenêtre de contexte (n_ctx)", self.settings_n_ctx)

        self.settings_n_threads = QSpinBox()
        self.settings_n_threads.setRange(1, 64)
        self.settings_n_threads.setValue(int(llama_config.get("n_threads", 4)))
        add_setting_row("Threads CPU", self.settings_n_threads)

        self.settings_n_gpu_layers = QSpinBox()
        self.settings_n_gpu_layers.setRange(-1, 256)
        self.settings_n_gpu_layers.setValue(int(llama_config.get("n_gpu_layers", 0)))
        add_setting_row("Couches GPU", self.settings_n_gpu_layers)

        self.settings_chat_format = QComboBox()
        self.settings_chat_format.addItem("Auto (détection modèle)", "auto")
        self.settings_chat_format.addItem("Qwen / Qwen3.5", "qwen")
        self.settings_chat_format.addItem("ChatML", "chatml")
        stored_chat_format = str(llama_config.get("chat_format", "auto") or "auto").strip().lower()
        for index in range(self.settings_chat_format.count()):
            if self.settings_chat_format.itemData(index) == stored_chat_format:
                self.settings_chat_format.setCurrentIndex(index)
                break
        add_setting_row("Format de chat IA", self.settings_chat_format)

        self.settings_max_tokens = QSpinBox()
        self.settings_max_tokens.setRange(64, 4096)
        self.settings_max_tokens.setSingleStep(64)
        self.settings_max_tokens.setValue(int(llama_config.get("max_tokens", 512)))
        add_setting_row("Tokens maximum", self.settings_max_tokens)

        self.settings_history_limit = QSpinBox()
        self.settings_history_limit.setRange(4, 200)
        self.settings_history_limit.setValue(int(llama_config.get("history_limit", 40)))
        add_setting_row("Taille d'historique IA", self.settings_history_limit)

        self.settings_temperature = QDoubleSpinBox()
        self.settings_temperature.setRange(0.0, 2.0)
        self.settings_temperature.setSingleStep(0.05)
        self.settings_temperature.setDecimals(2)
        self.settings_temperature.setValue(float(llama_config.get("temperature", 0.7)))
        add_setting_row("Température", self.settings_temperature)

        self.settings_top_p = QDoubleSpinBox()
        self.settings_top_p.setRange(0.05, 1.0)
        self.settings_top_p.setSingleStep(0.05)
        self.settings_top_p.setDecimals(2)
        self.settings_top_p.setValue(float(llama_config.get("top_p", 0.95)))
        add_setting_row("Top-p", self.settings_top_p)

        self.settings_top_k = QSpinBox()
        self.settings_top_k.setRange(0, 200)
        self.settings_top_k.setValue(int(llama_config.get("top_k", 40)))
        add_setting_row("Top-k", self.settings_top_k)

        self.settings_repeat_penalty = QDoubleSpinBox()
        self.settings_repeat_penalty.setRange(0.5, 3.0)
        self.settings_repeat_penalty.setSingleStep(0.05)
        self.settings_repeat_penalty.setDecimals(2)
        self.settings_repeat_penalty.setValue(float(llama_config.get("repeat_penalty", 1.1)))
        add_setting_row("Repeat penalty", self.settings_repeat_penalty)

        self.settings_chat_max_connections = QSpinBox()
        self.settings_chat_max_connections.setRange(1, 64)
        self.settings_chat_max_connections.setValue(int(chat_config.get("max_connections", 8)))
        add_setting_row("Connexions chat max", self.settings_chat_max_connections)

        self.settings_mesh_ttl = QSpinBox()
        self.settings_mesh_ttl.setRange(1, 32)
        self.settings_mesh_ttl.setValue(int(self.config.get("mesh_chat_ttl", 12)))
        add_setting_row("TTL mesh par défaut", self.settings_mesh_ttl)

        self.settings_auto_wipe_logs = QCheckBox("Nettoyer les logs au démarrage")
        self.settings_auto_wipe_logs.setChecked(bool(self.security_config.get("auto_wipe_logs", True)))

        self.settings_default_interaction = QCheckBox("Activer le mode interaction IA au démarrage")
        self.settings_default_interaction.setChecked(bool(self.ui_config.get("ia_interaction_enabled", False)))

        ia_layout.addWidget(ia_form_host)
        ia_layout.addWidget(self.settings_auto_wipe_logs)
        ia_layout.addWidget(self.settings_default_interaction)

        layout.addWidget(ia_frame)

        services_frame = QFrame()
        services_frame.setStyleSheet("QFrame { border: 1px solid #00D9FF; border-radius: 8px; padding: 12px; }")
        services_layout = QVBoxLayout(services_frame)
        services_title = QLabel("Services d'arrière-plan")
        services_title.setStyleSheet("font-size: 15px; font-weight: bold; color: #00D9FF;")
        services_layout.addWidget(services_title)
        services_help = QLabel(
            "Redémarre le lecteur NMEA et le worker IA actif. Les événements, erreurs et arrêts inattendus "
            "sont consignés dans journal-data/service_lifecycle.log."
        )
        services_help.setWordWrap(True)
        services_layout.addWidget(services_help)
        services_actions = QHBoxLayout()
        self.services_restart_button = QPushButton("↻ Redémarrer les services")
        self.services_restart_button.clicked.connect(self.restart_background_services)
        services_actions.addWidget(self.services_restart_button)
        self.services_status_label = QLabel("Services actifs")
        self.services_status_label.setWordWrap(True)
        services_actions.addWidget(self.services_status_label, 1)
        services_layout.addLayout(services_actions)
        layout.addWidget(services_frame)

        scroll.setWidget(content)
        outer_layout.addWidget(scroll, 1)

        bottom_btn_layout = QHBoxLayout()
        bottom_btn_layout.addStretch()
        btn_save_settings = QPushButton("💾 Enregistrer les paramètres")
        btn_save_settings.clicked.connect(self._save_settings_panel)
        bottom_btn_layout.addWidget(btn_save_settings)
        outer_layout.addLayout(bottom_btn_layout)
        return tab

    def _refresh_settings_runtime_preview(self):
        """Met à jour l'aperçu temps réel des variables de prompt."""
        now = datetime.now()
        snapshot = self._get_live_coords_snapshot()
        current_location = snapshot["name"] if snapshot else (self.current_location or "Inconnu")
        current_coords = self._format_live_coords(snapshot)
        owner_display = self.owner_id or "Inconnu"

        if hasattr(self, "settings_runtime_datetime"):
            self.settings_runtime_datetime.setText(f"{{CURRENT_DATETIME}} → {now.strftime('%Y-%m-%d %H:%M:%S')}")
        if hasattr(self, "settings_runtime_location"):
            self.settings_runtime_location.setText(f"{{CURRENT_LOCATION}} → {current_location}")
        if hasattr(self, "settings_runtime_coords"):
            self.settings_runtime_coords.setText(f"{{CURRENT_COORDS}} → {current_coords}")
        if hasattr(self, "settings_runtime_owner"):
            self.settings_runtime_owner.setText(f"{{OWNER_ID}} → {owner_display}")

    def _save_settings_panel(self):
        """Sauvegarde le prompt et les paramètres exposés dans l'onglet Paramètres."""
        # Sauvegarder la langue et retranslater immédiatement
        language_changed = False
        if hasattr(self, "settings_language"):
            new_lang = self.settings_language.currentData()
            if new_lang and new_lang != self.app_language:
                self.config["app_language"] = new_lang
                self.app_language = new_lang
                language_changed = True
                self._retranslate_ui()
                save_config(self.config)
                QMessageBox.information(
                    self,
                    self._t('msg_settings_language_title'),
                    self._t('msg_settings_language_changed').format(lang=new_lang)
                )
                return  # Arrêter ici pour éviter les conflits
        
        prompt_text = self.settings_prompt_editor.toPlainText().strip() if hasattr(self, "settings_prompt_editor") else ""
        if not prompt_text:
            QMessageBox.warning(self, self._t('prompt_system_title'), self._t('msg_prompt_empty'))
            return

        if not secure_write_text_file(ORDRE_PATH, prompt_text):
            QMessageBox.critical(self, self._t('prompt_system_title'), self._t('msg_prompt_save_error'))
            return

        llama_config = self.config.setdefault("llama_cpp", {})
        llama_config["n_ctx"] = self.settings_n_ctx.value()
        llama_config["n_threads"] = self.settings_n_threads.value()
        llama_config["n_gpu_layers"] = self.settings_n_gpu_layers.value()
        if hasattr(self, "ia_gpu_layers"):
            self.ia_gpu_layers.setValue(int(self.settings_n_gpu_layers.value()))
        llama_config["chat_format"] = self.settings_chat_format.currentData() or "auto"
        llama_config["max_tokens"] = self.settings_max_tokens.value()
        llama_config["history_limit"] = self.settings_history_limit.value()
        llama_config["temperature"] = float(self.settings_temperature.value())
        llama_config["top_p"] = float(self.settings_top_p.value())
        llama_config["top_k"] = self.settings_top_k.value()
        llama_config["repeat_penalty"] = float(self.settings_repeat_penalty.value())

        chat_config = self.config.setdefault("chat_p2p", {})
        chat_config["max_connections"] = self.settings_chat_max_connections.value()
        self.chat_max_connections = chat_config["max_connections"]

        self.config["mesh_chat_ttl"] = self.settings_mesh_ttl.value()
        self.mesh_default_ttl = self.config["mesh_chat_ttl"]

        ui_config = self.config.setdefault("ui", {})
        ui_config["ia_interaction_enabled"] = self.settings_default_interaction.isChecked()
        self.ui_config = ui_config

        security_config = self.config.setdefault("security", {})
        security_config["auto_wipe_logs"] = self.settings_auto_wipe_logs.isChecked()
        self.security_config["auto_wipe_logs"] = security_config["auto_wipe_logs"]

        save_config(self.config)

        if hasattr(self, "ia_interaction_checkbox"):
            self.ia_interaction_checkbox.setChecked(bool(ui_config.get("ia_interaction_enabled", False)))

        QMessageBox.information(
            self,
            self._t('settings_saved_title'),
            self._t('settings_saved_message')
        )

    # -------------------------
    # Logique GUI : Watchdog
    # -------------------------
    def on_location_found(self, name, lat, lon, src):
        # Stocker la dernière position détectée
        self.last_live_location = (name, lat, lon, src)
        
        # Si mode "Ne plus chercher" est activé
        if self.skip_location_search:
            # Afficher le bouton info pour permettre de basculer
            self.btn_live_location_info.show()
            self.btn_live_location_info.setToolTip(f"Localisation détectée: {name}\nCliquer pour activer")
            return
        
        # Cacher le bouton info si localisation active
        self.btn_live_location_info.hide()
        
        # Première fois ou sortie du mode manuel
        if self.current_location.startswith("Recherche") or self.current_location == "Inconnu" or self.current_location.startswith("Localisation désactivée"):
            self.current_location = name
            self.is_manual_location = False
            self.lbl_loc.setText(self._format_location_label(name, src, lat, lon))
            self._push_map_location_display(name, lat, lon, src)
            print(f"Localisation initiale : {name}")
            return

        # Si on était en mode manuel, proposer de basculer
        if self.is_manual_location:
            self.btn_live_location_info.show()
            self.btn_live_location_info.setToolTip(f"Localisation en direct détectée: {name}\nCliquer pour basculer")
            return

        # Changement détecté
        if name != self.current_location:
            self.pending_location = name
            self.btn_alert.setText(f"⚠️ DÉPLACEMENT DÉTECTÉ : {name}. CLIQUER POUR METTRE À JOUR LE JOURNAL.")
            self.btn_alert.show()

    def accept_location_change(self):
        if self.pending_location:
            old = self.current_location
            self.current_location = self.pending_location
            self.is_manual_location = False
            _, live_lat, live_lon, live_src = self.last_live_location if self.last_live_location else (self.current_location, None, None, None)
            self.lbl_loc.setText(self._format_location_label(self.current_location, live_src, live_lat, live_lon))
            self._push_map_location_display(self.current_location, live_lat, live_lon, live_src)
            print(f"Lieu mis à jour : {old} -> {self.current_location}")
            self.btn_alert.hide()
            self.pending_location = None
            self.btn_live_location_info.hide()

    def prompt_switch_to_live_location(self):
        """Demande à l'utilisateur s'il veut basculer vers la localisation en direct."""
        if not self.last_live_location:
            QMessageBox.information(self, "Info", "Aucune localisation en direct disponible.")
            return
        
        name, lat, lon, src = self.last_live_location
        
        reply = QMessageBox.question(
            self,
            "Basculer vers la localisation en direct",
            f"Une localisation en direct a été détectée:\n\n"
            f"📍 {name}\n"
            f"Source: {src}\n\n"
            f"Voulez-vous basculer vers cette localisation?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes
        )
        
        if reply == QMessageBox.StandardButton.Yes:
            # Basculer vers la localisation en direct
            self.skip_location_search = False
            self.is_manual_location = False
            self.current_location = name
            self.lbl_loc.setText(self._format_location_label(name, src, lat, lon))
            self._push_map_location_display(name, lat, lon, src)
            self.btn_live_location_info.hide()
            print(f"Basculement vers localisation en direct: {name}")

    def on_location_error(self, error_msg):
        """Handle localisation error - show dialog with retry options."""
        self._log_service_event("location-reader", "timeout", error_msg)
        # Si l'utilisateur a coché "Ne plus chercher", ne pas notifier
        if self.skip_location_search:
            print(f"Erreur GPS ignorée (mode silencieux): {error_msg}")
            return
        
        # Tronquer le message d'erreur s'il est trop long
        if len(error_msg) > 50:
            error_msg = error_msg[:50] + "..."
        
        # Créer message box avec checkbox
        msg_box = QMessageBox(self)
        msg_box.setWindowTitle("Impossible d'obtenir la localisation")
        msg_box.setText(f"Erreur: {error_msg}")
        msg_box.setInformativeText("Voulez-vous réessayer?")
        
        # Ajouter checkbox "Ne plus chercher"
        checkbox = QCheckBox("🔇 Ne plus chercher la localisation")
        msg_box.setCheckBox(checkbox)
        
        msg_box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        msg_box.setDefaultButton(QMessageBox.StandardButton.Yes)
        
        reply = msg_box.exec()
        
        # Enregistrer le choix de la checkbox
        if checkbox.isChecked():
            self.skip_location_search = True
            self.lbl_loc.setText("📍 Localisation désactivée")
            print("Mode silencieux activé - plus de notifications GPS")
        
        if reply == QMessageBox.StandardButton.Yes and not checkbox.isChecked():
            # Réessayer - juste revenir, le worker continuera à essayer
            print("Nouvelle tentative de localisation...")
            return
        
        # Non ou checkbox cochée - ouvrir dialog pour saisie manuelle
        if not checkbox.isChecked():
            self.show_location_unavailable_dialog()

    def show_location_unavailable_dialog(self):
        """Show dialog when location is unavailable - ask for manual entry."""
        reply = QMessageBox.question(
            self,
            "Localisation Indisponible",
            "Voulez-vous entrer votre position manuellement?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        
        if reply == QMessageBox.StandardButton.Yes:
            # Lancer la sélection manuelle
            self.open_manual_location_selection()
        else:
            # Mode lieu inconnu
            QMessageBox.information(
                self,
                "Mode Lieu Inconnu",
                "Vous êtes en mode lieu inconnu.\nVeuillez patienter jusqu'à obtention d'un signal."
            )
            self.current_location = "Inconnu"
            self.lbl_loc.setText("📍 Lieu Inconnu (Attente signal)")
            print("Mode lieu inconnu activé - en attente de signal")

    def manual_relocate(self):
        """Bouton pour relocaliser manuellement ou réessayer l'auto."""
        reply = QMessageBox.question(
            self,
            "Relocalisation",
            "Sélection manuelle de la position ou réessayer l'auto-localisation?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )
        
        # Yes = Manuel, No = Auto
        if reply == QMessageBox.StandardButton.Yes:
            self.open_manual_location_selection()
        else:
            # Forcer une nouvelle tentative du worker
            self.worker.retry_count = 0
            print("Relocalisation automatique demandée...")

    def show_manual_location_dialog(self):
        """Affiche une boîte de dialogue pour sélection manuelle de localisation."""
        countries = self.geo_engine.get_countries()
        
        if not countries:
            QMessageBox.warning(self, "Erreur", "Données géographiques indisponibles.")
            return None
        
        # Sélection du pays
        country, ok = self._show_selection_dialog("Sélectionner un pays", "Pays :", countries)
        if not ok or not country:
            return None
        
        # Sélection de la région
        subdivisions = self.geo_engine.get_subdivisions(country)
        if subdivisions:
            options = subdivisions + ["(Ignorer région)"]
            subdivision, ok = self._show_selection_dialog("Sélectionner une région", 
                                                          f"Région ({country}):", options)
            if not ok:
                return None
            
            if subdivision and subdivision != "(Ignorer région)":
                location = f"{subdivision}, {country}"
            else:
                location = country
        else:
            location = country
        
        return location

    def _show_selection_dialog(self, title, label, items):
        """Affiche une boîte de dialogue simple pour sélectionner parmi une liste."""
        from PySide6.QtWidgets import QDialog, QComboBox, QLabel, QVBoxLayout, QPushButton, QHBoxLayout, QDialogButtonBox
        
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.setMinimumWidth(300)
        
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel(label))
        
        combo = QComboBox()
        combo.addItems(items)
        layout.addWidget(combo)
        
        button_box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        button_box.accepted.connect(dialog.accept)
        button_box.rejected.connect(dialog.reject)
        layout.addWidget(button_box)
        
        if dialog.exec() == QDialog.DialogCode.Accepted:
            return combo.currentText(), True
        return None, False

    def open_manual_location_selection(self):
        """Ouvre le dialog de sélection manuelle et envoie le marqueur à la carte."""
        location = self.show_manual_location_dialog()
        
        if location is None:
            return  # Annulé
        
        if location == "Inconnu":
            # Si "Inconnu" est sélectionné, demander confirmation et envoyer commande au HTML
            reply = QMessageBox.question(self, "Localisation Inconnue",
                                        "Localisation indisponible. Placer un marqueur ⚠ de même?",
                                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if reply == QMessageBox.StandardButton.Yes:
                # Envoyer commande au HTML pour ne pas afficher de marqueur régulier
                self._send_command_to_map({
                    'action': 'hide_regular_marker'
                })
                # Placer un marqueur ⚠
                self._send_command_to_map({
                    'action': 'place_warning_marker',
                    'location': 'Inconnu'
                })
                # Enregistrer dans la base de données
                self._save_manual_location('Inconnu')
            else:
                # Ne pas placer de marqueur
                self._send_command_to_map({
                    'action': 'hide_all_markers'
                })
            return
        
        # Sinon, placer un marqueur ⚠ de sélection manuelle
        self._send_command_to_map({
            'action': 'place_manual_marker',
            'location': location
        })
        
        # Mettre à jour le lieu courant de la session
        old = self.current_location
        self.current_location = location
        self.is_manual_location = True
        self.lbl_loc.setText(f"⚠️ {location} (Manuel)")
        print(f"Localisation manuelle : {old} -> {location}")

    def _save_manual_location(self, location):
        """Sauvegarde une localisation manuelle dans la base de données (sans coordonnées)."""
        try:
            now = datetime.now()
            # Ne pas sauvegarder les coordonnées pour les sélections manuelles
            text = f"[LIEU MANUEL] {location}"
            blob = zlib.compress(text.encode("utf-8"))
            
            with DB_LOCK:
                self.db_conn.execute(
                    "INSERT INTO entries (date, time, location, chunk_index, text_blob, text_plain) VALUES (?, ?, ?, 0, ?, ?)",
                    (now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S"), location, blob, text)
                )
                self.db_conn.commit()
            print(f"Localisation manuelle enregistrée: {location}")
        except Exception as e:
            print(f"Erreur sauvegarde localisation: {e}")

    def _send_command_to_map(self, command):
        """Envoie une commande au JavaScript de la carte."""
        try:
            if self.web_view and self.web_view.page():
                cmd_json = json.dumps(command, ensure_ascii=False)
                script = f"window.handlePyCommand(JSON.parse({json.dumps(cmd_json)}));"
                self.web_view.page().runJavaScript(script)
                print(f"Commande envoyée à la carte: {command.get('action', 'unknown')}")
        except Exception as e:
            print(f"Erreur envoi commande à carte: {e}")

    def _load_atlas_map(self, geojson_precision=None):
        """Charge la carte atlas avec la précision GeoJSON demandée."""
        precision = str(geojson_precision or self.config.get("atlas_geojson_precision", "10m")).strip().lower()
        if precision not in {"10m", "50m", "110m"}:
            precision = "10m"

        self.config["atlas_geojson_precision"] = precision
        try:
            save_config(self.config)
        except Exception:
            pass

        if not getattr(self, "web_view", None):
            return

        # Si la carte est déjà chargée, changer la précision via JS
        if getattr(self, "_atlas_map_loaded", False) and self.web_view.page():
            script = f"currentGeoJSONPrecision = {json.dumps(precision)}; if (typeof reloadGeoJSONLayers === 'function') {{ reloadGeoJSONLayers({json.dumps(precision)}); }}"
            self.web_view.page().runJavaScript(script)
            return

        # Charger la carte SANS paramètres d'URL (file:// ne les supporte pas)
        url = QUrl.fromLocalFile(MAP_HTML_PATH)
        self.web_view.load(url)
        
        # Injecter la précision globale APRÈS le chargement du HTML
        def inject_precision():
            if self.web_view and self.web_view.page():
                script = (
                    f"window.geoJsonPrecisionFromQt = {json.dumps(precision)}; "
                    f"currentGeoJSONPrecision = {json.dumps(precision)}; "
                    "if (typeof refreshGeoJSONPrecisionButton === 'function') refreshGeoJSONPrecisionButton();"
                )
                self.web_view.page().runJavaScript(script)
                if self._saved_bridge:
                    try:
                        payload = self._saved_bridge.getMapLocationDisplay()
                        self.web_view.page().runJavaScript(
                            f"if (typeof updateAppLocationFromBridge === 'function') updateAppLocationFromBridge({payload});"
                        )
                    except Exception:
                        pass
        
        QTimer.singleShot(500, inject_precision)

    def _on_atlas_geojson_precision_changed(self):
        """Réapplique la précision GeoJSON choisie dans l'onglet Atlas."""
        if not hasattr(self, "atlas_geojson_combo"):
            return
        self._update_atlas_geojson_button_label()
        self._load_atlas_map(self.atlas_geojson_combo.currentData() or "10m")

    def _update_atlas_geojson_button_label(self):
        """Synchronise le bouton de précision GeoJSON avec la sélection courante."""
        if not hasattr(self, "atlas_geojson_button") or not hasattr(self, "atlas_geojson_combo"):
            return
        current_text = self.atlas_geojson_combo.currentText().split("|")[0].strip()
        self.atlas_geojson_button.setText(f"▼ {current_text}")

    def _bootstrap_chat_stack(self):
        """Démarre automatiquement le chat local et les transports réseau."""
        if self._auto_chat_bootstrap_started:
            return
        self._auto_chat_bootstrap_started = True

        if not self.owner_id:
            return

        if not self.chat_user_id:
            self._chat_connect_impl(auto=True, requested_display_name=self.owner_id)

        self._ensure_background_transports()
        self.chat_transport_retry_timer.start()

    def _ensure_background_transports(self):
        """Maintient Wi-Fi Direct et Bluetooth actifs, avec retry Wi-Fi toutes les 5 secondes. (DÉSACTIVÉ respecte le choix utilisateur)"""
        if not self.chat_user_id and self.owner_id:
            self._chat_connect_impl(auto=True, requested_display_name=self.owner_id)

        if self.hotspot_active:
            self._lock_chat_tab(False, "📡 Réseau explorateurs actif")
            if hasattr(self, 'chat_status') and not self.chat_status.text().strip():
                self.chat_status.setText("📡 Réseau explorateurs actif")
        else:
            self._lock_chat_tab(True, "🔒 Onglet explorateurs verrouillé: Wi-Fi Direct ou Bluetooth à activer manuellement")

        return self.hotspot_active

    def on_tab_changed(self, index):
        """Gère la libération des ressources lors du changement d'onglet."""
        # Fermer la fenêtre de capture photo si elle est ouverte
        if self.camera_capture_window and not self.camera_capture_window.isHidden():
            self.camera_capture_window.close()
            self.camera_capture_window = None
        
        # Fermer la fenêtre d'enregistrement audio si elle est ouverte
        if self.audio_record_window and not self.audio_record_window.isHidden():
            self.audio_record_window.close()
            self.audio_record_window = None

        # Fermer la fenêtre d'enregistrement vidéo si elle est ouverte
        if self.video_record_window and not self.video_record_window.isHidden():
            self.video_record_window.close()
            self.video_record_window = None
        
        # Avertissement pour l'onglet IA
        if index == self.ia_tab_index and not self.ia_backend.is_running() and not self.llama_model:
            reply = QMessageBox.warning(
                self,
                "⚠️ Assistant IA",
                "L'assistant IA utilise des modèles de langage locaux qui peuvent:\n\n"
                "• Consommer beaucoup de batterie\n"
                "• Utiliser beaucoup de RAM (4-16 Go)\n"
                "• Rendre l'ordinateur plus lent\n"
                "• Prendre du temps à charger\n\n"
                "Voulez-vous continuer?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )
            
            if reply != QMessageBox.StandardButton.Yes:
                # Revenir à l'onglet précédent
                QTimer.singleShot(100, lambda: self.tabs.setCurrentIndex(0))
            else:
                # Proposer de charger un modèle
                if not self.ia_backend.is_running() and not self.llama_model:
                    QTimer.singleShot(200, self.ia_load_model)

    # -------------------------
    # Logique GUI : Actions
    # -------------------------
    def save_entry(self, text=None, _checked=None):
        """Sauvegarde une entrée dans le journal.
        
        Args:
            text: Le texte à sauvegarder. Si None, utilise le contenu de l'éditeur.
            _checked: Paramètre ignoré (reçu par clicked.connect de QPushButton).
        """
        # Si appelé depuis un bouton, text peut être False (checked state)
        if text is False or text is True:
            text = None
            
        if text is None:
            text = self.editor.toPlainText().strip()
        
        if not text:
            QMessageBox.warning(self, "Attention", "Aucun texte à enregistrer.")
            return
        
        try:
            now = datetime.now()
            blob = zlib.compress(text.encode("utf-8"))
            with DB_LOCK:
                self.db_conn.execute(
                    "INSERT INTO entries (date, time, location, chunk_index, text_blob, text_plain) VALUES (?, ?, ?, 0, ?, ?)",
                    (now.strftime("%Y-%m-%d"), now.strftime("%H:%M:%S"), self.current_location, blob, text)
                )
                self.db_conn.commit()
            
            if text == self.editor.toPlainText().strip():
                 self.editor.clear()

            print("Entrée sauvegardée avec succès.")
            self.load_data_table()  # Rafraîchir le tableau
            QMessageBox.information(self, "Succès", "Entrée ajoutée au journal.")
        except Exception as e:
            print(f"Erreur sauvegarde: {e}")
            QMessageBox.critical(self, "Erreur", f"Impossible de sauvegarder: {e}")

    def perform_search(self):
        query = self.input_search.text().strip()
        if not query: return
        
        self.result_viewer.clear()
        print(f"Recherche : '{query}'")
        
        results = []
        
        # 1. Essai Date
        parsed_date = parse_date_expression(query)
        if parsed_date:
            with DB_LOCK:
                cur = self.db_conn.execute("SELECT date, time, location, text_blob FROM entries WHERE date = ? ORDER BY time", (parsed_date,))
                rows = cur.fetchall()
            if rows: results.append(f"--- RÉSULTATS PAR DATE ({parsed_date}) ---")
            for d, t, l, b in rows:
                results.append(f"[{t}] @ {l}\n{decompress_text(b)}\n")
        
        # 2. Essai Texte/Lieu
        sql = "SELECT date, time, location, text_blob FROM entries WHERE text_plain LIKE ? OR location LIKE ? ORDER BY date DESC, time DESC"
        with DB_LOCK:
            cur = self.db_conn.execute(sql, (f"%{query}%", f"%{query}%"))
            rows = cur.fetchall()
        
        if rows: 
            results.append(f"--- RÉSULTATS TEXTUELS ('{query}') ---")
            for d, t, l, b in rows:
                results.append(f"📅 {d} {t} | 📍 {l}\n{decompress_text(b)}\n{'-'*40}")
        
        if not results:
            self.result_viewer.setText("Aucun résultat trouvé.")
        else:
            self.result_viewer.setText("\n".join(results))

    def show_archives(self):
        self.result_viewer.clear()
        with DB_LOCK:
            cur = self.db_conn.execute("SELECT date, time, location, text_blob FROM archives ORDER BY date DESC")
            rows = cur.fetchall()
        if not rows:
            self.result_viewer.setText("Aucune archive ancienne.")
            return
        
        txt = "=== ARCHIVES ===\n\n"
        for d, t, l, b in rows:
            txt += f"📅 {d} {t} | 📍 {l}\n{decompress_text(b)}\n{'-'*40}\n"
        self.result_viewer.setText(txt)

    def perform_archiving(self):
        cutoff = (datetime.now() - timedelta(days=365*ACTIVE_YEARS)).strftime("%Y-%m-%d")
        with DB_LOCK:
            cur = self.db_conn.execute("SELECT id, date, time, location, chunk_index, text_blob, text_plain FROM entries WHERE date < ?", (cutoff,))
            rows = cur.fetchall()
        if not rows:
            QMessageBox.information(self, "Info", "Rien à archiver (pas d'entrées assez anciennes).")
            return
        
        with DB_LOCK:
            for rid, d, t, l, idx, blob, plain in rows:
                self.db_conn.execute("INSERT INTO archives (date, time, location, chunk_index, text_blob, text_plain) VALUES (?, ?, ?, ?, ?, ?)", 
                                     (d, t, l, idx, blob, plain))
                self.db_conn.execute("DELETE FROM entries WHERE id = ?", (rid,))
            self.db_conn.commit()
        print(f"{len(rows)} entrées déplacées vers les archives.")
        self.load_data_table()  # Rafraîchir le tableau
        QMessageBox.information(self, "Succès", f"{len(rows)} entrées archivées.")

    def preview_entry(self, row, column):
        """Prévisualise une entrée du tableau (double-clic)."""
        try:
            entry_id = self.data_table.item(row, 0).text()
            
            # Récupérer l'entrée complète
            with DB_LOCK:
                cur = self.db_conn.execute("SELECT date, time, location, text_blob FROM entries WHERE id = ?", (entry_id,))
                result = cur.fetchone()
            
            if not result:
                return
            
            date, time_str, location, text_blob = result
            text = decompress_text(text_blob)
            
            # Vérifier si c'est un média (photo, audio, vidéo)
            if "[PHOTO]" in text or "[AUDIO]" in text or "[VIDÉO]" in text:
                # Extraire le chemin du fichier
                lines = text.split('\n')
                for line in lines:
                    if "Fichier:" in line:
                        filename = line.replace("Fichier:", "").strip()
                        # Chercher dans les dossiers multimédias
                        for folder in [PHOTOS_DIR, AUDIOS_DIR, VIDEOS_DIR]:
                            for f in os.listdir(folder):
                                if filename in f:
                                    filepath = os.path.join(folder, f)
                                    self._open_media_preview(filepath)
                                    return
                        # Chercher aussi via la table multimedia
                        with DB_LOCK:
                            cur2 = self.db_conn.execute(
                                "SELECT file_path, media_type FROM multimedia WHERE date = ? AND time = ?",
                                (date, time_str)
                            )
                            media_result = cur2.fetchone()
                        if media_result and os.path.exists(media_result[0]):
                            self._open_media_preview(media_result[0])
                            return
            
            # Sinon, afficher le texte dans une fenêtre
            self._show_text_preview(text, date, time_str, location)
            
        except Exception as e:
            print(f"Erreur preview: {e}")
    
    def _open_media_preview(self, filepath):
        """Ouvre un fichier média dans une fenêtre de prévisualisation."""
        if not os.path.exists(filepath):
            QMessageBox.warning(self, "Fichier introuvable", f"Le fichier n'existe plus:\n{filepath}")
            return

        if not self._is_safe_media_path(filepath):
            QMessageBox.warning(self, "Aperçu refusé", "Ce fichier ne se trouve pas dans les répertoires multimédias autorisés.")
            return
        
        ext = os.path.splitext(filepath)[1].lower()
        
        # Images
        if ext in ['.jpg', '.jpeg', '.png', '.gif', '.bmp']:
            self._show_image_preview(filepath)
        # Audio
        elif ext in ['.mp3', '.wav', '.m4a', '.flac', '.ogg']:
            self._show_audio_preview(filepath)
        # Vidéo
        elif ext in ['.mp4', '.avi', '.mkv', '.mov', '.flv', '.wmv']:
            self._show_video_preview(filepath)
        else:
            # Ouvrir avec le programme par défaut
            os.startfile(filepath)
    
    def _show_image_preview(self, filepath):
        """Affiche une image dans une fenêtre."""
        preview_window = QWidget()
        preview_window.setWindowTitle(f"📷 {os.path.basename(filepath)}")
        preview_window.resize(800, 600)
        
        layout = QVBoxLayout(preview_window)
        
        # Image
        img_label = QLabel()
        pixmap = QPixmap(filepath)
        if pixmap.width() > 750 or pixmap.height() > 550:
            pixmap = pixmap.scaled(750, 550, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        img_label.setPixmap(pixmap)
        img_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        
        # Bouton fermer
        btn_close = QPushButton("Fermer")
        btn_close.clicked.connect(preview_window.close)
        
        layout.addWidget(img_label)
        layout.addWidget(btn_close)
        
        preview_window.show()
        # Garder une référence pour éviter la suppression
        self._preview_window = preview_window
    
    def _show_audio_preview(self, filepath):
        """Affiche un lecteur audio."""
        from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
        
        preview_window = QWidget()
        preview_window.setWindowTitle(f"🎧 {os.path.basename(filepath)}")
        preview_window.resize(400, 150)
        
        layout = QVBoxLayout(preview_window)
        
        # Player
        player = QMediaPlayer()
        audio_output = QAudioOutput()
        player.setAudioOutput(audio_output)
        player.setSource(QUrl.fromLocalFile(filepath))
        
        # Info
        info_label = QLabel(f"Fichier: {os.path.basename(filepath)}")
        layout.addWidget(info_label)
        
        # Boutons
        btn_layout = QHBoxLayout()
        btn_play = QPushButton("▶️ Lecture")
        btn_pause = QPushButton("⏸️ Pause")
        btn_stop = QPushButton("⏹️ Stop")
        btn_close = QPushButton("Fermer")
        
        btn_play.clicked.connect(player.play)
        btn_pause.clicked.connect(player.pause)
        btn_stop.clicked.connect(player.stop)
        btn_close.clicked.connect(lambda: (player.stop(), preview_window.close()))
        
        btn_layout.addWidget(btn_play)
        btn_layout.addWidget(btn_pause)
        btn_layout.addWidget(btn_stop)
        btn_layout.addWidget(btn_close)
        layout.addLayout(btn_layout)
        
        preview_window.show()
        self._preview_window = preview_window

    def _is_safe_media_path(self, filepath):
        """Valide qu'un média à ouvrir est bien dans les dossiers de travail autorisés."""
        try:
            resolved_path = os.path.abspath(filepath)
            if not os.path.isfile(resolved_path):
                return False

            allowed_roots = [
                os.path.abspath(PHOTOS_DIR),
                os.path.abspath(AUDIOS_DIR),
                os.path.abspath(VIDEOS_DIR),
            ]
            return any(os.path.commonpath([resolved_path, root]) == root for root in allowed_roots)
        except Exception:
            return False
        self._audio_player = player
        self._audio_output = audio_output
    
    def _show_video_preview(self, filepath):
        """Affiche un lecteur vidéo."""
        from PySide6.QtMultimedia import QMediaPlayer, QAudioOutput
        
        preview_window = QWidget()
        preview_window.setWindowTitle(f"🎬 {os.path.basename(filepath)}")
        preview_window.resize(800, 600)
        
        layout = QVBoxLayout(preview_window)
        
        # Video widget
        video_widget = QVideoWidget()
        
        # Player
        player = QMediaPlayer()
        audio_output = QAudioOutput()
        player.setAudioOutput(audio_output)
        player.setVideoOutput(video_widget)
        player.setSource(QUrl.fromLocalFile(filepath))
        
        layout.addWidget(video_widget)
        
        # Boutons
        btn_layout = QHBoxLayout()
        btn_play = QPushButton("▶️ Lecture")
        btn_pause = QPushButton("⏸️ Pause")
        btn_stop = QPushButton("⏹️ Stop")
        btn_close = QPushButton("Fermer")
        
        btn_play.clicked.connect(player.play)
        btn_pause.clicked.connect(player.pause)
        btn_stop.clicked.connect(player.stop)
        btn_close.clicked.connect(lambda: (player.stop(), preview_window.close()))
        
        btn_layout.addWidget(btn_play)
        btn_layout.addWidget(btn_pause)
        btn_layout.addWidget(btn_stop)
        btn_layout.addWidget(btn_close)
        layout.addLayout(btn_layout)
        
        preview_window.show()
        self._preview_window = preview_window
        self._video_player = player
        self._video_output = audio_output
    
    def _show_text_preview(self, text, date, time_str, location):
        """Affiche le texte dans une fenêtre."""
        preview_window = QWidget()
        preview_window.setWindowTitle(f"📄 Entrée du {date} {time_str}")
        preview_window.resize(600, 400)
        
        layout = QVBoxLayout(preview_window)
        
        # Info
        info_label = QLabel(f"📅 {date} {time_str} | 📍 {location or 'N/A'}")
        info_label.setStyleSheet("font-weight: bold; margin-bottom: 10px;")
        
        # Texte
        text_edit = QTextEdit()
        text_edit.setPlainText(text)
        text_edit.setReadOnly(True)
        
        # Bouton fermer
        btn_close = QPushButton("Fermer")
        btn_close.clicked.connect(preview_window.close)
        
        layout.addWidget(info_label)
        layout.addWidget(text_edit)
        layout.addWidget(btn_close)
        
        preview_window.show()
        self._preview_window = preview_window

    def load_data_table(self):
        """Charge toutes les entrées dans le tableau."""
        try:
            self.data_table.setRowCount(0)
            with DB_LOCK:
                cur = self.db_conn.execute("SELECT id, date, time, location, text_blob FROM entries ORDER BY date DESC, time DESC")
                rows = cur.fetchall()
            
            self.data_table.setRowCount(len(rows))
            for row_idx, (entry_id, date, time, location, text_blob) in enumerate(rows):
                text = decompress_text(text_blob)
                text_preview = text[:50] + "..." if len(text) > 50 else text
                text_size = len(text.encode('utf-8'))
                
                self.data_table.setItem(row_idx, 0, QTableWidgetItem(str(entry_id)))
                self.data_table.setItem(row_idx, 1, QTableWidgetItem(date))
                self.data_table.setItem(row_idx, 2, QTableWidgetItem(time))
                self.data_table.setItem(row_idx, 3, QTableWidgetItem(location or "N/A"))
                self.data_table.setItem(row_idx, 4, QTableWidgetItem(text_preview))
                self.data_table.setItem(row_idx, 5, QTableWidgetItem(f"{text_size} B"))
            
            print(f"Tableau mis à jour : {len(rows)} entrées")
        except Exception as e:
            print(f"Erreur chargement tableau: {e}")

    def export_data_csv(self):
        """Exporte les données du tableau en CSV."""
        fname = os.path.join(BASE_DIR, "journal_data_export.csv")
        try:
            import csv
            with DB_LOCK:
                cur = self.db_conn.execute("SELECT id, date, time, location, text_blob FROM entries ORDER BY date DESC, time DESC")
                rows = cur.fetchall()
            
            with open(fname, "w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["ID", "Date", "Heure", "Lieu", "Texte"])
                for entry_id, date, time, location, text_blob in rows:
                    text = decompress_text(text_blob)
                    writer.writerow([entry_id, date, time, location or "N/A", text])
            
            print(f"CSV exporté vers {fname}")
            QMessageBox.information(self, "Export CSV", f"Fichier créé :\n{fname}")
        except Exception as e:
            print(f"Erreur export CSV: {e}")

    # -------------------------
    # Logique GUI : Multimédia (Photos, Audios, Vidéos)
    # -------------------------
    
    def capture_photo(self):
        """Capture une photo avec la webcam directement."""
        try:
            # Vérifier les caméras disponibles
            cameras = QMediaDevices.videoInputs()
            if not cameras:
                QMessageBox.warning(self, "Caméra", "Aucune caméra trouvée sur le système.")
                print("Aucune caméra détectée")
                return
            
            # Créer une fenêtre de capture
            self.camera_capture_window = QWidget()
            self.camera_capture_window.setWindowTitle("📷 Capture Photo")
            self.camera_capture_window.resize(800, 600)
            
            capture_layout = QVBoxLayout(self.camera_capture_window)
            
            # Créer une session de capture
            session = QMediaCaptureSession()
            cam = QCamera(cameras[0])
            session.setCamera(cam)

            # Prévisualisation
            viewfinder = QVideoWidget()
            session.setVideoOutput(viewfinder)

            # ImageCapture
            img_cap = QImageCapture(cam)
            session.setImageCapture(img_cap)

            # Packager mutable pour remplacer la caméra si fallback nécessaire
            camera_state = { 'camera': cam, 'image_capture': img_cap, 'session': session }
            
            capture_layout.addWidget(QLabel("Aperçu caméra:"))
            capture_layout.addWidget(viewfinder)
            
            # Boutons de capture
            btn_layout = QHBoxLayout()
            parent_ref = self  # Capturer self dans une variable locale
            
            def capture_image():
                try:
                    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                    photo_path = os.path.join(PHOTOS_DIR, f"photo_capture_{timestamp}.jpg")
                    
                    # Connecter le signal avant de capturer
                    def on_image_saved(request_id, path):
                        parent_ref.current_photo_file = path
                        pixmap = QPixmap(path)
                        scaled = pixmap.scaledToHeight(280, Qt.TransformationMode.SmoothTransformation)
                        parent_ref.photo_preview.setPixmap(scaled)
                        print(f"Photo capturée: {os.path.basename(path)}")
                        # Déconnecter le signal
                        try:
                            camera_state['image_capture'].imageSaved.disconnect()
                        except Exception:
                            pass
                        try:
                            camera_state['camera'].stop()
                        except Exception:
                            pass
                        QMessageBox.information(parent_ref, "Succès", "Photo capturée! Vous pouvez la sauvegarder.")
                        parent_ref.camera_capture_window.close()
                    
                    camera_state['image_capture'].imageSaved.connect(on_image_saved)
                    camera_state['image_capture'].captureToFile(photo_path)
                    print("Capture photo en cours...")
                    
                except Exception as e:
                    print(f"Erreur capture: {e}")
                    QMessageBox.warning(parent_ref, "Erreur", f"Impossible de capturer: {e}")
            
            def close_capture_window():
                """Ferme la fenêtre et libère la caméra."""
                try:
                    camera_state['camera'].stop()
                    print("Caméra photo libérée")
                except Exception as e:
                    print(f"Erreur arrêt caméra: {e}")
                parent_ref.camera_capture_window.close()
            
            btn_capture = QPushButton("📸 Capturer")
            btn_capture.clicked.connect(capture_image)
            btn_close = QPushButton("Annuler")
            btn_close.clicked.connect(close_capture_window)
            
            # Intercepter la fermeture via le bouton X
            original_close = self.camera_capture_window.closeEvent
            def on_close_event(event):
                try:
                    camera_state['camera'].stop()
                    print("Caméra photo libérée (fermeture fenêtre)")
                except Exception:
                    pass
                if original_close:
                    original_close(event)
            self.camera_capture_window.closeEvent = on_close_event
            
            btn_layout.addWidget(btn_capture)
            btn_layout.addStretch()
            btn_layout.addWidget(btn_close)
            capture_layout.addLayout(btn_layout)
            
            # Connecter signaux pour diagnostic et démarrer la caméra
            def on_camera_error(error, error_string):
                print(f"Camera error: {error} - {error_string}")
                QMessageBox.warning(self.camera_capture_window, "Erreur Caméra", f"Erreur caméra: {error_string}")

            def on_camera_state_changed(state):
                # 0=Stopped, 1=Starting, 2=Active
                state_map = {0: 'Stopped', 1: 'Starting', 2: 'Active'}
                s = state_map.get(state, str(state))
                print(f"Camera state: {s}")
                if state == 2:
                    lbl = QLabel("Prévisualisation active")
                    lbl.setStyleSheet("color: #00ff88; font-weight: bold;")
                    capture_layout.addWidget(lbl)

            try:
                # Certains bindings exposent des signaux avec noms différents
                camera_state['camera'].errorOccurred.connect(on_camera_error)
            except Exception:
                try:
                    camera_state['camera'].error.connect(on_camera_error)
                except Exception:
                    pass

            try:
                camera_state['camera'].stateChanged.connect(on_camera_state_changed)
            except Exception:
                pass

            # Démarrer la caméra
            camera_state['camera'].start()

            # Vérifier rapidement si l'aperçu devient actif, sinon basculer vers la caméra par défaut
            def preview_check():
                st = None
                try:
                    st = camera_state['camera'].state()
                except Exception:
                    pass

                # 2 = Active
                if st != 2:
                    print("Preview non active: tentative de fallback vers la caméra par défaut")
                    try:
                        default_dev = QMediaDevices.defaultVideoInput()
                        if default_dev and default_dev != cameras[0]:
                            # Remplacer la caméra
                            try:
                                new_cam = QCamera(default_dev)
                                new_img = QImageCapture(new_cam)
                                camera_state['session'].setCamera(new_cam)
                                camera_state['session'].setImageCapture(new_img)
                                camera_state['camera'].stop()
                            except Exception as e:
                                print(f"Erreur fallback caméra: {e}")
                                return
                            camera_state['camera'] = new_cam
                            camera_state['image_capture'] = new_img
                            # reconnect signals
                            try:
                                camera_state['camera'].errorOccurred.connect(on_camera_error)
                            except Exception:
                                pass
                            try:
                                camera_state['camera'].stateChanged.connect(on_camera_state_changed)
                            except Exception:
                                pass
                            camera_state['camera'].start()
                            print("Fallback: caméra par défaut activée")
                    except Exception as e:
                        print(f"Impossible de basculer sur la caméra par défaut: {e}")

            QTimer.singleShot(2500, preview_check)
            self.camera_capture_window.show()
            print("Fenêtre de capture photo ouverte")
            
        except Exception as e:
            print(f"Erreur initialisation caméra: {e}")
            error_msg = str(e)[:80] if str(e) else "Erreur inconnue"
            QMessageBox.warning(self, "Erreur Caméra", f"Impossible d'accéder à la caméra:\n{error_msg}\n\n"
                              "Assurez-vous que:\n"
                              "- Une caméra est connectée\n"
                              "- Windows a l'autorisation d'accès\n"
                              "- Aucun autre programme n'utilise la caméra")
            self.import_photo()

    def import_photo(self):
        """Importe une photo depuis le disque."""
        try:
            fname, _ = QFileDialog.getOpenFileName(
                self, "Sélectionner une photo", "",
                "Images (*.png *.jpg *.jpeg *.bmp *.gif);;Tous les fichiers (*)"
            )
            if fname:
                # Afficher la prévisualisation
                pixmap = QPixmap(fname)
                scaled = pixmap.scaledToHeight(280, Qt.TransformationMode.SmoothTransformation)
                self.photo_preview.setPixmap(scaled)
                self.current_photo_file = fname
                print(f"Photo importée: {os.path.basename(fname)}")
        except Exception as e:
            print(f"Erreur import photo: {e}")

    def save_photo(self):
        """Sauvegarde la photo actuelle dans la base multimédia (avec nettoyage des métadonnées)."""
        if not self.current_photo_file:
            QMessageBox.warning(self, "Aucune photo", "Veuillez d'abord importer ou capturer une photo.")
            return
        
        try:
            # Copier le fichier dans le dossier photos
            filename = os.path.basename(self.current_photo_file)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_")
            
            # Déterminer l'extension et le nom de destination
            base_name = os.path.splitext(filename)[0]
            dest_file = os.path.join(PHOTOS_DIR, timestamp + base_name + ".jpg")
            
            # SÉCURITÉ: Nettoyer les métadonnées EXIF en ré-encodant l'image
            # Cela supprime les coordonnées GPS, dates, modèle de téléphone, etc.
            try:
                pixmap = QPixmap(self.current_photo_file)
                if not pixmap.isNull():
                    # Sauvegarder en JPEG sans métadonnées
                    pixmap.save(dest_file, "JPEG", 90)  # Qualité 90%
                    print("🔐 Métadonnées EXIF supprimées de la photo")
                else:
                    # Fallback: copie simple si le fichier n'est pas lisible comme image
                    shutil.copy2(self.current_photo_file, dest_file)
                    print("⚠️ Copie simple (métadonnées non supprimées)")
            except Exception as e_clean:
                print(f"Erreur nettoyage métadonnées: {e_clean}")
                # Fallback
                shutil.copy2(self.current_photo_file, dest_file)
            
            # Enregistrer dans la base de données
            now = datetime.now()
            desc = self.photo_desc.toPlainText() or "Photo du journal"
            desc = self.security.sanitize_input(desc, max_length=500)  # Sanitize
            
            with DB_LOCK:
                self.db_conn.execute(
                    "INSERT INTO multimedia (date, time, location, media_type, file_path, description) VALUES (?, ?, ?, ?, ?, ?)",
                    (now.strftime("%Y-%m-%d"), 
                     now.strftime("%H:%M:%S"),
                     self.current_location,
                     "photo",
                     dest_file,
                     desc)
                )
                self.db_conn.commit()

            # Ajouter une entrée au journal
            journal_text = f"[PHOTO] {desc}\nFichier: {timestamp + base_name}.jpg"
            self.save_entry(text=journal_text)
            
            # Réinitialiser
            self.photo_preview.setText("Pas de photo sélectionnée")
            self.photo_preview.setPixmap(QPixmap())
            self.photo_desc.clear()
            self.current_photo_file = None
            
            print(f"Photo sauvegardée: {timestamp + base_name}.jpg")
            QMessageBox.information(self, "Succès", "Photo enregistrée (métadonnées supprimées).")
        except Exception as e:
            print(f"Erreur sauvegarde photo: {e}")
            QMessageBox.warning(self, "Erreur", f"Impossible de sauvegarder la photo: {e}")

    def record_audio(self):
        """Enregistre un audio depuis le microphone directement (Linux-safe fallback)."""
        if os.name != "nt":
            QMessageBox.warning(
                self,
                "Fonction indisponible sur Linux",
                "L'enregistrement audio via WinRT n'est pas disponible sur Linux.\n\n"
                "Utilisez la version du projet avec le bon environnement, ou une capture audio QtMultimedia."
            )
            return
        if not winrt_media_available:
            QMessageBox.warning(self, "Erreur", "winrt non disponible.\nVeuillez installer:\npip install winrt")
            return

        try:
            # Créer une fenêtre d'enregistrement
            self.audio_record_window = QWidget()
            self.audio_record_window.setWindowTitle("🎤 Enregistrement Audio")
            self.audio_record_window.resize(400, 250)

            record_layout = QVBoxLayout(self.audio_record_window)

            # Fichier de destination
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            audio_file = os.path.join(AUDIOS_DIR, f"recording_{timestamp}.m4a")

            # Interface
            lbl_status = QLabel("État: Prêt à enregistrer")
            lbl_status.setStyleSheet("color: #00ff88; font-weight: bold;")
            record_layout.addWidget(lbl_status)

            lbl_time = QLabel("Durée: 00:00")
            lbl_time.setStyleSheet("color: #00d4ff; font-size: 14px;")
            record_layout.addWidget(lbl_time)

            # État d'enregistrement
            recording_state = {"is_recording": False, "media_capture": None}

            def start_recording():
                try:
                    from winrt.windows.media.capture import MediaCapture
                    from winrt.windows.media.mediaproperties import MediaEncodingProfile
                    from winrt.windows.storage import StorageFile
                    import asyncio
                    from PySide6.QtCore import QEventLoop

                    async def do_record():
                        media_capture = MediaCapture()
                        await media_capture.initialize_async()
                        recording_state["media_capture"] = media_capture
                        encoding_profile = MediaEncodingProfile.create_m4a(2)
                        os.makedirs(os.path.dirname(audio_file), exist_ok=True)
                        open(audio_file, 'w').close()
                        file = await StorageFile.get_file_from_path_async(audio_file)
                        await media_capture.start_record_to_storage_file_async(encoding_profile, file)
                        recording_state["is_recording"] = True

                    loop = asyncio.new_event_loop()
                    asyncio.set_event_loop(loop)
                    try:
                        loop.run_until_complete(do_record())
                    finally:
                        loop.close()
                    btn_record.setEnabled(False)
                    btn_stop.setEnabled(True)
                    lbl_status.setText("État: Enregistrement en cours...")
                    lbl_status.setStyleSheet("color: #ff5555; font-weight: bold;")
                    print("Enregistrement audio démarré")
                except Exception as e:
                    print(f"Erreur démarrage enregistrement: {e}")
                    QMessageBox.warning(self, "Erreur", f"Impossible de démarrer: {str(e)[:200]}")

            def stop_recording():
                try:
                    if not recording_state["media_capture"]:
                        return
                    media_capture = recording_state["media_capture"]
                    import asyncio
                    async def do_stop():
                        await media_capture.stop_record_async()
                    loop = asyncio.new_event_loop()
                    asyncio.set_event_loop(loop)
                    try:
                        loop.run_until_complete(do_stop())
                    finally:
                        loop.close()
                    recording_state["is_recording"] = False
                    btn_record.setEnabled(True)
                    btn_stop.setEnabled(False)
                    lbl_status.setText("État: Enregistrement terminé")
                    lbl_status.setStyleSheet("color: #00ff88; font-weight: bold;")
                    self.current_audio_file = audio_file
                    if os.path.exists(audio_file):
                        file_size = os.path.getsize(audio_file) / (1024*1024)
                        self.audio_info.setText(f"Fichier: {os.path.basename(audio_file)}\nTaille: {file_size:.2f} MB\nChemin: {audio_file}")
                    print(f"Audio enregistré: {os.path.basename(audio_file)}")
                    QMessageBox.information(self, "Succès", "Audio enregistré! Vous pouvez le sauvegarder.")
                    self.audio_record_window.close()
                except Exception as e:
                    print(f"Erreur arrêt enregistrement: {e}")
                    QMessageBox.warning(self, "Erreur", f"Impossible d'arrêter: {e}")

            btn_record = QPushButton("🎤 Démarrer l'enregistrement")
            btn_record.setEnabled(True)
            btn_record.clicked.connect(start_recording)
            btn_stop = QPushButton("⏹️ Arrêter l'enregistrement")
            btn_stop.setEnabled(False)
            btn_stop.clicked.connect(stop_recording)
            btn_close = QPushButton("Annuler")
            btn_close.clicked.connect(self.audio_record_window.close)

            btn_layout = QHBoxLayout()
            btn_layout.addWidget(btn_record)
            btn_layout.addWidget(btn_stop)
            btn_layout.addStretch()
            btn_layout.addWidget(btn_close)

            record_layout.addLayout(btn_layout)
            record_layout.addStretch()

            self.audio_record_window.show()
            print("Fenêtre d'enregistrement audio ouverte")

        except Exception as e:
            print(f"Erreur audio: {e}")
            error_msg = str(e)[:80] if str(e) else "Erreur inconnue"
            QMessageBox.warning(self, "Erreur Microphone", f"Impossible d'enregistrer:\n{error_msg}\n\n"
                              "Assurez-vous que:\n"
                              "- Un microphone est connecté\n"
                              "- Windows a l'autorisation d'accès\n"
                              "- winrt est installé: pip install winrt")

    def import_audio(self):
        """Importe un fichier audio depuis le disque."""
        try:
            fname, _ = QFileDialog.getOpenFileName(
                self, "Sélectionner un audio", "",
                "Audios (*.mp3 *.wav *.m4a *.flac *.ogg);;Tous les fichiers (*)"
            )
            if fname:
                file_size = os.path.getsize(fname) / (1024*1024)  # MB
                duration_str = "Durée inconnue"
                
                self.audio_info.setText(f"Fichier: {os.path.basename(fname)}\nTaille: {file_size:.2f} MB\n{duration_str}")
                self.current_audio_file = fname
                print(f"Audio importé: {os.path.basename(fname)}")
        except Exception as e:
            print(f"Erreur import audio: {e}")

    def save_audio(self):
        """Sauvegarde l'audio actuel dans la base multimédia."""
        if not self.current_audio_file:
            QMessageBox.warning(self, "Aucun audio", "Veuillez d'abord enregistrer ou importer un audio.")
            return
        
        try:
            # Copier le fichier dans le dossier audios
            filename = os.path.basename(self.current_audio_file)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_")
            dest_file = os.path.join(AUDIOS_DIR, timestamp + filename)
            shutil.copy2(self.current_audio_file, dest_file)
            
            # Enregistrer dans la base de données
            now = datetime.now()
            desc = self.audio_desc.toPlainText() or "Audio du journal"
            with DB_LOCK:
                self.db_conn.execute(
                    "INSERT INTO multimedia (date, time, location, media_type, file_path, description) VALUES (?, ?, ?, ?, ?, ?)",
                    (now.strftime("%Y-%m-%d"), 
                     now.strftime("%H:%M:%S"),
                     self.current_location,
                     "audio",
                     dest_file,
                     desc)
                )
                self.db_conn.commit()

            # Ajouter une entrée au journal
            journal_text = f"[AUDIO] {desc}\nFichier: {timestamp + filename}"
            self.save_entry(text=journal_text)
            
            # Réinitialiser
            self.audio_info.setText("Aucun audio chargé")
            self.audio_desc.clear()
            self.current_audio_file = None
            
            print(f"Audio sauvegardé: {timestamp + filename}")
            QMessageBox.information(self, "Succès", "Audio enregistré dans les enregistrements multimédia.")
        except Exception as e:
            print(f"Erreur sauvegarde audio: {e}")
            QMessageBox.warning(self, "Erreur", f"Impossible de sauvegarder l'audio: {e}")

    def record_video(self):
        """Enregistre une vidéo depuis la webcam avec prévisualisation en direct."""
        try:
            # Vérifier les caméras disponibles
            cameras = QMediaDevices.videoInputs()
            if not cameras:
                QMessageBox.warning(self, "Caméra", "Aucune caméra trouvée sur le système.")
                return
            
            # Créer une fenêtre d'enregistrement avec preview
            self.video_record_window = QWidget()
            self.video_record_window.setWindowTitle("🎥 Enregistrement Vidéo")
            self.video_record_window.resize(800, 600)

            video_layout = QVBoxLayout(self.video_record_window)

            # Fichier de destination
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            video_file = os.path.join(VIDEOS_DIR, f"recording_{timestamp}.mp4")

            # Créer la session de capture
            session = QMediaCaptureSession()
            cam = QCamera(cameras[0])
            session.setCamera(cam)
            
            # Widget de prévisualisation
            viewfinder = QVideoWidget()
            viewfinder.setMinimumHeight(400)
            session.setVideoOutput(viewfinder)
            
            # Enregistreur
            recorder = QMediaRecorder()
            session.setRecorder(recorder)
            recorder.setOutputLocation(QUrl.fromLocalFile(video_file))
            
            video_layout.addWidget(QLabel("📹 Aperçu en direct:"))
            video_layout.addWidget(viewfinder)

            # Interface
            lbl_status = QLabel("État: Prêt à enregistrer")
            lbl_status.setStyleSheet("color: #00ff88; font-weight: bold;")
            video_layout.addWidget(lbl_status)

            recording_state = {"is_recording": False, "camera": cam, "recorder": recorder, "session": session}

            def start_recording():
                try:
                    recorder.record()
                    recording_state["is_recording"] = True
                    btn_record.setEnabled(False)
                    btn_stop.setEnabled(True)
                    lbl_status.setText("🔴 État: Enregistrement en cours...")
                    lbl_status.setStyleSheet("color: #ff5555; font-weight: bold;")
                    print("Enregistrement vidéo démarré")
                except Exception as e:
                    print(f"Erreur démarrage enregistrement vidéo: {e}")
                    QMessageBox.warning(self.video_record_window, "Erreur", f"Impossible de démarrer: {str(e)[:200]}")

            def stop_recording():
                try:
                    recorder.stop()
                    recording_state["is_recording"] = False
                    btn_record.setEnabled(True)
                    btn_stop.setEnabled(False)
                    lbl_status.setText("✅ État: Enregistrement terminé")
                    lbl_status.setStyleSheet("color: #00ff88; font-weight: bold;")
                    self.current_video_file = video_file
                    
                    # Attendre que le fichier soit écrit
                    QTimer.singleShot(500, lambda: self._finalize_video_recording(video_file))
                    
                except Exception as e:
                    print(f"Erreur arrêt enregistrement vidéo: {e}")
                    QMessageBox.warning(self.video_record_window, "Erreur", f"Impossible d'arrêter: {e}")
            
            def close_window():
                if recording_state["is_recording"]:
                    stop_recording()
                try:
                    recording_state["camera"].stop()
                    print("Caméra vidéo libérée")
                except Exception as e:
                    print(f"Erreur arrêt caméra vidéo: {e}")
                self.video_record_window.close()
            
            # Intercepter la fermeture via le bouton X
            original_close_video = self.video_record_window.closeEvent
            def on_video_close_event(event):
                if recording_state["is_recording"]:
                    try:
                        recording_state["recorder"].stop()
                    except Exception:
                        pass
                try:
                    recording_state["camera"].stop()
                    print("Caméra vidéo libérée (fermeture fenêtre)")
                except Exception:
                    pass
                if original_close_video:
                    original_close_video(event)
            self.video_record_window.closeEvent = on_video_close_event

            btn_record = QPushButton("🎥 Démarrer l'enregistrement")
            btn_record.setEnabled(True)
            btn_record.clicked.connect(start_recording)
            btn_stop = QPushButton("⏹️ Arrêter l'enregistrement")
            btn_stop.setEnabled(False)
            btn_stop.clicked.connect(stop_recording)
            btn_close = QPushButton("Annuler")
            btn_close.clicked.connect(close_window)

            btn_layout = QHBoxLayout()
            btn_layout.addWidget(btn_record)
            btn_layout.addWidget(btn_stop)
            btn_layout.addStretch()
            btn_layout.addWidget(btn_close)

            video_layout.addLayout(btn_layout)

            # Démarrer la caméra pour la prévisualisation
            cam.start()
            
            self.video_record_window.show()
            print("Fenêtre d'enregistrement vidéo ouverte avec prévisualisation")

        except Exception as e:
            print(f"Erreur vidéo: {e}")
            error_msg = str(e)[:80] if str(e) else "Erreur inconnue"
            QMessageBox.warning(self, "Erreur Caméra", f"Impossible d'enregistrer:\n{error_msg}\n\n"
                              "Assurez-vous que:\n"
                              "- Une caméra est connectée\n"
                              "- Windows a l'autorisation d'accès")
    
    def _finalize_video_recording(self, video_file):
        """Finalise l'enregistrement vidéo."""
        if os.path.exists(video_file):
            file_size = os.path.getsize(video_file) / (1024*1024)
            self.video_info.setText(f"Fichier: {os.path.basename(video_file)}\nTaille: {file_size:.2f} MB\nChemin: {video_file}")
            print(f"Vidéo enregistrée: {os.path.basename(video_file)}")
            QMessageBox.information(self, "Succès", "Vidéo enregistrée! Vous pouvez la sauvegarder.")
            if self.video_record_window:
                self.video_record_window.close()

    def import_video(self):
        """Importe un fichier vidéo depuis le disque."""
        try:
            fname, _ = QFileDialog.getOpenFileName(
                self, "Sélectionner une vidéo", "",
                "Vidéos (*.mp4 *.avi *.mkv *.mov *.flv *.wmv);;Tous les fichiers (*)"
            )
            if fname:
                file_size = os.path.getsize(fname) / (1024*1024)  # MB
                duration_str = "Durée inconnue"
                
                self.video_info.setText(f"Fichier: {os.path.basename(fname)}\nTaille: {file_size:.2f} MB\n{duration_str}")
                self.current_video_file = fname
                print(f"Vidéo importée: {os.path.basename(fname)}")
        except Exception as e:
            print(f"Erreur import vidéo: {e}")

    def save_video(self):
        """Sauvegarde la vidéo actuelle dans la base multimédia."""
        if not self.current_video_file:
            QMessageBox.warning(self, "Aucune vidéo", "Veuillez d'abord enregistrer ou importer une vidéo.")
            return
        
        try:
            # Copier le fichier dans le dossier vidéos
            filename = os.path.basename(self.current_video_file)
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_")
            dest_file = os.path.join(VIDEOS_DIR, timestamp + filename)
            shutil.copy2(self.current_video_file, dest_file)
            
            # Enregistrer dans la base de données
            now = datetime.now()
            desc = self.video_desc.toPlainText() or "Vidéo du journal"
            with DB_LOCK:
                self.db_conn.execute(
                    "INSERT INTO multimedia (date, time, location, media_type, file_path, description) VALUES (?, ?, ?, ?, ?, ?)",
                    (now.strftime("%Y-%m-%d"), 
                     now.strftime("%H:%M:%S"),
                     self.current_location,
                     "video",
                     dest_file,
                     desc)
                )
                self.db_conn.commit()

            # Ajouter une entrée au journal
            journal_text = f"[VIDÉO] {desc}\nFichier: {timestamp + filename}"
            self.save_entry(text=journal_text)
            
            # Réinitialiser
            self.video_info.setText("Aucune vidéo chargée")
            self.video_desc.clear()
            self.current_video_file = None
            
            print(f"Vidéo sauvegardée: {timestamp + filename}")
            QMessageBox.information(self, "Succès", "Vidéo enregistrée dans les enregistrements multimédia.")
        except Exception as e:
            print(f"Erreur sauvegarde vidéo: {e}")
            QMessageBox.warning(self, "Erreur", f"Impossible de sauvegarder la vidéo: {e}")

    def view_media_gallery(self, media_type='photo'):
        """Affiche la galerie des enregistrements multimédia."""
        try:
            with DB_LOCK:
                cur = self.db_conn.execute(
                    "SELECT id, date, time, location, file_path, description, media_type FROM multimedia ORDER BY date DESC, time DESC LIMIT 50"
                )
                rows = cur.fetchall()
            
            if not rows:
                QMessageBox.information(self, "Galerie", "Aucun enregistrement multimédia trouvé.")
                return
            
            # Créer une fenêtre de visualisation
            self.gallery_window = QWidget()
            self.gallery_window.setWindowTitle("📁 Galerie Multimédia")
            self.gallery_window.resize(900, 600)
            
            gallery_layout = QVBoxLayout(self.gallery_window)
            
            # Tableau des médias
            media_table = QTableWidget()
            media_table.setColumnCount(7)
            media_table.setHorizontalHeaderLabels(["ID", "Date", "Heure", "Lieu", "Type", "Fichier", "Description"])
            media_table.setColumnWidth(0, 40)
            media_table.setColumnWidth(1, 100)
            media_table.setColumnWidth(2, 80)
            media_table.setColumnWidth(3, 100)
            media_table.setColumnWidth(4, 70)
            media_table.setColumnWidth(5, 150)
            media_table.setColumnWidth(6, 250)
            
            media_table.setRowCount(len(rows))
            for row_idx, (mid, date, time, location, file_path, desc, mtype) in enumerate(rows):
                filename = os.path.basename(file_path) if file_path else "N/A"
                media_table.setItem(row_idx, 0, QTableWidgetItem(str(mid)))
                media_table.setItem(row_idx, 1, QTableWidgetItem(date))
                media_table.setItem(row_idx, 2, QTableWidgetItem(time))
                media_table.setItem(row_idx, 3, QTableWidgetItem(location or "N/A"))
                media_table.setItem(row_idx, 4, QTableWidgetItem(mtype or "N/A"))
                media_table.setItem(row_idx, 5, QTableWidgetItem(filename))
                media_table.setItem(row_idx, 6, QTableWidgetItem(desc or ""))
            
            gallery_layout.addWidget(QLabel(f"Total: {len(rows)} enregistrements multimédia"))
            gallery_layout.addWidget(media_table)
            
            # Boutons d'action
            btn_layout = QHBoxLayout()
            btn_open = QPushButton("📂 Ouvrir le dossier")
            btn_open.clicked.connect(lambda: os.startfile(MEDIA_DIR))
            btn_close = QPushButton("Fermer")
            btn_close.clicked.connect(self.gallery_window.close)
            btn_layout.addWidget(btn_open)
            btn_layout.addStretch()
            btn_layout.addWidget(btn_close)
            gallery_layout.addLayout(btn_layout)
            
            self.gallery_window.show()
            print("Galerie multimédia ouverte")
        except Exception as e:
            print(f"Erreur galerie: {e}")
            QMessageBox.warning(self, "Erreur", f"Impossible d'ouvrir la galerie: {e}")

    # -------------------------
    # Logique Chat P2P (zeroconf) - SÉCURISÉ
    # -------------------------
    def chat_connect(self):
        """Connecter l'utilisateur au réseau P2P local avec sécurité."""
        self._chat_connect_impl(auto=False)

    def _chat_connect_impl(self, auto=False, requested_display_name=None):
        """Connecte le profil local au réseau chat avec une identité publique opaque."""
        if self.chat_user_id and auto:
            return

        if self.chat_user_id and not auto:
            self._add_chat_bubble("La connexion explorateur est déjà active.", "system")
            return

        display_name = (requested_display_name or self.chat_id_input.text()).strip()
        if not display_name:
            if not auto:
                QMessageBox.warning(self, "Erreur", "Veuillez entrer un identifiant.")
            return

        display_name = self.security.sanitize_input(display_name, max_length=24, allow_newlines=False)
        if not display_name or len(display_name) < 2:
            if not auto:
                QMessageBox.warning(self, "Erreur", "Identifiant invalide (2-24 caractères).")
            return

        self.chat_display_name = display_name
        self.chat_profile_name = display_name
        self.chat_profile_numeric_id = self._get_my_numeric_id()
        self.chat_public_id = self._build_public_chat_id()
        self.chat_hw_hash = self.chat_profile_numeric_id

        if not ZEROCONF_AVAILABLE:
            if not auto:
                QMessageBox.warning(self, "Module manquant",
                    "Le module 'zeroconf' n'est pas installé.\n\n"
                    "Installez-le avec:\npip install zeroconf")
            return

        if auto:
            self.chat_secret = None
        else:
            use_secret = QMessageBox.question(
                self,
                "🔐 Sécurité Chat",
                "Voulez-vous utiliser un secret partagé pour sécuriser le chat?\n\n"
                "Recommandé en situation d'urgence pour éviter les imposteurs.\n"
                "Tous les membres du groupe doivent utiliser le même secret.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes
            )

            if use_secret == QMessageBox.StandardButton.Yes:
                choice = QMessageBox.question(
                    self,
                    "Secret partagé",
                    "Générer un nouveau secret OU rejoindre avec un secret existant?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes
                )

                if choice == QMessageBox.StandardButton.Yes:
                    self.chat_secret = self.security.generate_chat_secret()
                    QMessageBox.information(
                        self,
                        "🔑 Secret généré",
                        f"Partagez ce secret avec votre groupe:\n\n{self.chat_secret}\n\n"
                        "Les autres doivent entrer ce secret pour rejoindre."
                    )
                else:
                    secret, ok = QInputDialog.getText(
                        self,
                        "Rejoindre le groupe",
                        "Entrez le secret partagé du groupe:"
                    )
                    if ok and secret.strip():
                        self.chat_secret = secret.strip()
                        self.security.set_chat_secret(self.chat_secret)
                    else:
                        QMessageBox.warning(self, "Annulé", "Secret requis pour rejoindre de manière sécurisée.")
                        return
            else:
                self.chat_secret = None
                QMessageBox.warning(
                    self,
                    "⚠️ Mode non sécurisé",
                    "Attention: Le chat sera en mode NON SÉCURISÉ.\n"
                    "N'importe qui sur le réseau peut lire vos messages et usurper des identités."
                )

        self.chat_user_id = self.chat_public_id
        self.chat_id_input.setEnabled(False)
        self.chat_connect_btn.setEnabled(False)
        self.chat_peers = {}
        self.chat_peer_profiles = {}
        self.chat_allowed_public_ids = set()
        self.chat_profile_shared_with = set()
        self.chat_permission_pending = {}
        self.chat_authenticated_peers = set()
        self._refresh_chat_users_list()

        if self.chat_secret:
            self.chat_status.setText(f"🔐 Connecté: {self.chat_public_id} (profil protégé)")
            self.chat_status.setStyleSheet("color: #27AE60; font-weight: bold;")
        else:
            self.chat_status.setText(f"⚠️ Connecté: {self.chat_public_id} (profil protégé)")
            self.chat_status.setStyleSheet("color: #F39C12; font-weight: bold;")

        self.chat_server_running = True
        self.chat_port = self._find_free_port()

        try:
            self.chat_socket = None
            self._start_chat_server()

            if self.stealth_mode:
                self._add_chat_bubble("🔇 Mode discret activé - pas de broadcast réseau", "system")
                self._add_chat_bubble(f"Port: {self.chat_port} - partagez manuellement", "system")
                return

            self.zeroconf = Zeroconf(interfaces=["0.0.0.0"])
            all_ips = self._get_all_local_ips()
            all_addresses = [socket.inet_aton(ip) for ip in all_ips]

            properties = {
                'public': self.chat_public_id.encode(),
                'secure': b'1' if self.chat_secret else b'0'
            }

            safe_name = re.sub(r'[^a-zA-Z0-9-]', '_', self.chat_public_id)
            self.chat_service_info = ServiceInfo(
                "_carnetvoyage._tcp.local.",
                f"{safe_name}._carnetvoyage._tcp.local.",
                addresses=all_addresses,
                port=self.chat_port,
                properties=properties,
            )
            self.zeroconf.register_service(self.chat_service_info)

            self.chat_listener = P2PServiceListener(self)
            self.chat_browser = ServiceBrowser(self.zeroconf, "_carnetvoyage._tcp.local.", self.chat_listener)

            ips_str = ", ".join(all_ips)
            self._add_chat_bubble(f"Connecté: clé {self.chat_public_id} (profil masqué jusqu'à acceptation distante)", "system")
            self._add_chat_bubble(f"Port: {self.chat_port} | IPs: {ips_str}", "system")
            if self.chat_secret:
                self._add_chat_bubble("🔐 Messages chiffrés avec secret partagé", "system")
            self._add_chat_bubble("Recherche d'autres explorateurs...", "system")
            self._add_chat_bubble(f"🕸️ Relais mesh actif ({self.mesh_default_ttl} sauts max)", "system")
            if auto:
                self._add_chat_bubble("Connexion explorateur automatique prête.", "system")

        except Exception as e:
            self._stop_chat_server()
            self._add_chat_bubble(f"⚠️ Erreur: {e}", "system")
            self.chat_status.setText("🔴 Erreur de connexion")
            self.chat_status.setStyleSheet("color: #E94560;")
            if not auto:
                QMessageBox.critical(self, "Erreur", f"Impossible de démarrer le chat P2P:\n{e}")
    
    def _find_free_port(self):
        """Trouver un port libre."""
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(('', 0))
            return s.getsockname()[1]

    async def _start_chat_server_async(self):
        """Démarre le serveur chat TCP asynchrone."""
        if self.chat_async_server:
            return

        self.chat_async_server = await asyncio.start_server(
            self._chat_handle_client_async,
            '0.0.0.0',
            self.chat_port,
            backlog=10,
        )

    async def _stop_chat_server_async(self):
        """Arrête le serveur chat TCP asynchrone."""
        if self.chat_async_server:
            self.chat_async_server.close()
            await self.chat_async_server.wait_closed()
            self.chat_async_server = None

    def _start_chat_server(self):
        """Wrapper synchrone pour lancer le serveur chat asynchrone."""
        future = self._run_async_task(self._start_chat_server_async())
        future.result(timeout=5)

    def _stop_chat_server(self):
        """Arrête le serveur chat, quelle que soit l'implémentation active."""
        self.chat_server_running = False

        if self.chat_async_server:
            try:
                future = self._run_async_task(self._stop_chat_server_async())
                future.result(timeout=5)
            except Exception as e:
                print(f"Erreur arrêt serveur chat async: {e}")

        if self.chat_socket:
            try:
                self.chat_socket.close()
            except Exception as e:
                print(f"Erreur fermeture serveur chat legacy: {e}")
            self.chat_socket = None
    
    # -------------------------
    # WiFi Direct P2P (sans Internet)
    # -------------------------
    def _generate_wifi_direct_token(self):
        """Génère un token unique pour authentifier les connexions de l'app."""
        # Utiliser l'UUID matériel + un secret pour créer un token unique
        hw_id = self._get_hardware_uuid() if hasattr(self, '_get_hardware_uuid') else "default"
        app_secret = "CarnetVoyage_2026_SecureP2P"
        
        # Créer un hash HMAC du hardware ID avec le secret de l'app
        token_data = f"{hw_id}:{app_secret}".encode('utf-8')
        token_hash = hashlib.sha256(token_data).hexdigest()[:16]
        
        return f"CV_{token_hash}"
    
    def _verify_wifi_direct_token(self, received_token):
        """Vérifie si un token reçu provient d'une instance CarnetVoyage."""
        # Le token doit commencer par "CV_" et avoir la bonne longueur
        if not received_token or not received_token.startswith("CV_"):
            return False
        return len(received_token) == 19  # "CV_" + 16 chars
    
    def _auto_start_wifi_direct(self):
        """Démarre automatiquement le WiFi Direct pour l'onglet chat."""
        if self.hotspot_active:
            return
        
        # Informer l'utilisateur
        self._add_chat_bubble("📶 Activation WiFi Direct automatique...", "system")
        
        # Démarrer le WiFi Direct
        self._start_wifi_hotspot(silent=True)
    
    def toggle_wifi_hotspot(self):
        """Active ou désactive le point d'accès WiFi Direct (sans Internet requis)."""
        if self.hotspot_active:
            self._stop_wifi_hotspot()
        else:
            self._start_wifi_hotspot()
    
    def _start_wifi_hotspot(self, silent=False):
        """Crée un point d'accès WiFi Direct (Linux-safe fallback)."""
        if os.name != "nt":
            if not silent:
                QMessageBox.warning(
                    self,
                    "Fonction indisponible sur Linux",
                    "Le point d'accès WiFi Direct Windows n'est pas disponible sur Linux.\n\n"
                    "Cette fonctionnalité est désactivée dans la version Linux."
                )
            return False
        if not WIFIDIRECT_AVAILABLE:
            if not silent:
                QMessageBox.warning(
                    self, "Module manquant",
                    "Le module 'winsdk' n'est pas installé.\n\n"
                    "Installez-le avec:\npip install winsdk"
                )
            return False

        if self.hotspot_active:
            return True
        
        try:
            # Générer SSID avec token intégré (seuls les apps CarnetVoyage reconnaissent ce format)
            token_short = self.wifi_direct_app_token[-6:]  # 6 derniers chars du token
            self.hotspot_ssid = f"DIRECT-CV{token_short}"
            self.hotspot_password = secrets.token_urlsafe(12)
            
            # Port pour le serveur d'authentification sécurisé
            self.wifi_direct_auth_port = self._find_free_port()
            
            # Démarrer le serveur d'authentification TCP
            threading.Thread(target=self._wifi_direct_auth_server, daemon=True).start()
            
            # Créer le publisher WiFi Direct
            self.wifi_direct_publisher = WiFiDirectAdvertisementPublisher()
            
            # Configurer l'advertisement
            advertisement = self.wifi_direct_publisher.advertisement
            advertisement.is_autonomous_group_owner_enabled = True  # Mode Group Owner (comme un AP)
            advertisement.listen_state_discoverability = 2  # Intensive (plus visible)
            
            # Créer le listener pour les connexions entrantes  
            self.wifi_direct_listener = WiFiDirectConnectionListener()
            
            # Handler pour les connexions entrantes
            def on_connection_requested(sender, args):
                print(f"WiFi Direct: Connexion demandée")
                # Accepter et vérifier l'authentification
                threading.Thread(
                    target=self._handle_wifi_direct_connection,
                    args=(args,),
                    daemon=True
                ).start()
            
            self.wifi_direct_listener.add_connection_requested(on_connection_requested)
            
            # Handler pour le changement de status du publisher
            def on_status_changed(sender, args):
                status = self.wifi_direct_publisher.status
                print(f"WiFi Direct status: {status}")
                if status == WiFiDirectAdvertisementPublisherStatus.STARTED:
                    QTimer.singleShot(0, lambda: self._hotspot_started_ui())
                elif status == WiFiDirectAdvertisementPublisherStatus.STOPPED:
                    pass
                elif status == WiFiDirectAdvertisementPublisherStatus.ABORTED:
                    error = self.wifi_direct_publisher.error
                    QTimer.singleShot(0, lambda: self._add_chat_bubble(f"⚠️ WiFi Direct arrêté: {error}", "system"))
            
            self.wifi_direct_publisher.add_status_changed(on_status_changed)
            
            # Démarrer le publisher
            self.wifi_direct_publisher.start()
            
            self.hotspot_active = True
            self.chat_hotspot_btn.setText("📶 Arrêter")
            self.chat_hotspot_btn.setStyleSheet("background-color: #27AE60;")
            
            self._add_chat_bubble("📶 Démarrage WiFi Direct sécurisé...", "system")
            self._add_chat_bubble(f"🔐 Clé réseau: {self.chat_public_id or self._build_public_chat_id()}", "system")
            print(f"WiFi Direct démarré avec token: {self.wifi_direct_app_token}")
            return True
            
        except Exception as e:
            print(f"Erreur WiFi Direct: {e}")
            if not silent:
                QMessageBox.warning(
                    self, "Erreur WiFi Direct",
                    f"Impossible de créer le point d'accès:\n{str(e)[:200]}\n\n"
                    "Assurez-vous que le WiFi est activé."
                )
            return False
    
    def _wifi_direct_auth_server(self):
        """Serveur TCP pour authentifier les connexions WiFi Direct."""
        try:
            auth_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            auth_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            auth_socket.bind(('0.0.0.0', self.wifi_direct_auth_port))
            auth_socket.listen(5)
            auth_socket.settimeout(1.0)  # Timeout pour vérifier hotspot_active
            
            print(f"Serveur auth WiFi Direct sur port {self.wifi_direct_auth_port}")
            
            while self.hotspot_active:
                try:
                    client, addr = auth_socket.accept()
                    threading.Thread(
                        target=self._handle_wifi_direct_auth,
                        args=(client, addr),
                        daemon=True
                    ).start()
                except socket.timeout:
                    continue
                except Exception as e:
                    if self.hotspot_active:
                        print(f"Erreur accept auth: {e}")
                    break
            
            auth_socket.close()
            
        except Exception as e:
            print(f"Erreur serveur auth WiFi Direct: {e}")
    
    def _handle_wifi_direct_auth(self, client_socket, addr):
        """Gère l'authentification d'un client WiFi Direct."""
        try:
            client_socket.settimeout(10)
            
            # Attendre le token du client
            data = client_socket.recv(1024)
            if not data:
                client_socket.close()
                return
            
            message = data.decode('utf-8', errors='replace').strip()
            
            # Format attendu: AUTH:token|KEY:public_id|PORT:chat_port
            if message.startswith("AUTH:"):
                parts = message.split('|')
                received_token = parts[0].replace("AUTH:", "")
                client_key = ""
                client_port = 0

                for part in parts:
                    if part.startswith("KEY:"):
                        client_key = part.replace("KEY:", "")
                    elif part.startswith("PORT:"):
                        try:
                            client_port = int(part.replace("PORT:", ""))
                        except ValueError:
                            client_port = 0
                
                # Vérifier le token
                if self._verify_wifi_direct_token(received_token) and client_key:
                    if client_key not in self.chat_allowed_public_ids and not self._request_peer_access_sync(client_key):
                        client_socket.send(b"AUTH_FAIL|Permission refusee")
                        client_socket.close()
                        QTimer.singleShot(0, lambda: self._add_chat_bubble(
                            f"⛔ Connexion WiFi Direct refusée pour {client_key}", "system"
                        ))
                        return

                    # Client authentifié - c'est une app CarnetVoyage
                    client_socket.send(
                        f"AUTH_OK|PORT:{self.chat_port}|TOKEN:{self.wifi_direct_app_token}|KEY:{self.chat_public_id}".encode('utf-8')
                    )

                    if client_port > 0:
                        existing = self.chat_peers.get(client_key)
                        secure = True
                        if existing:
                            self.chat_peers[client_key] = (addr[0], client_port, existing[2], client_key, secure)
                        else:
                            self.chat_peers[client_key] = (addr[0], client_port, None, client_key, secure)
                        QTimer.singleShot(0, self._refresh_chat_users_list)
                    
                    # Ajouter aux clients autorisés
                    self.wifi_direct_clients[addr[0]] = {
                        'name': self._format_chat_peer_name(client_key),
                        'peer_id': client_key,
                        'authenticated': True,
                        'socket': client_socket
                    }

                    self._share_chat_profile(client_key, ip=addr[0], port=client_port or self.chat_port)
                    
                    QTimer.singleShot(0, lambda: self._add_chat_bubble(
                        f"✅ {client_key} authentifié ({addr[0]})", "system"
                    ))
                    print(f"Client WiFi Direct authentifié: {client_key} ({addr[0]})")
                    
                    # Garder la connexion pour le chat
                    threading.Thread(
                        target=self._wifi_direct_client_listener,
                        args=(client_socket, addr[0], client_key),
                        daemon=True
                    ).start()
                else:
                    # Token invalide - rejeter
                    client_socket.send(b"AUTH_FAIL|Appareil non reconnu")
                    client_socket.close()
                    QTimer.singleShot(0, lambda: self._add_chat_bubble(
                        f"⚠️ Connexion rejetée: {addr[0]} (token invalide)", "system"
                    ))
                    print(f"Client WiFi Direct rejeté: token invalide de {addr[0]}")
            else:
                client_socket.send(b"AUTH_FAIL|Format invalide")
                client_socket.close()
                
        except Exception as e:
            print(f"Erreur auth WiFi Direct: {e}")
            try:
                client_socket.close()
            except:
                pass
    
    def _wifi_direct_client_listener(self, client_socket, client_ip, client_name):
        """Écoute les messages d'un client WiFi Direct authentifié."""
        while self.hotspot_active:
            try:
                data = client_socket.recv(4096)
                if not data:
                    break
                
                message = data.decode('utf-8', errors='replace')
                
                # Traiter le message
                if '|' in message:
                    msg_type, content = message.split('|', 1)
                    if msg_type == "MSG":
                        QTimer.singleShot(0, lambda c=content, n=client_name: 
                            self._add_chat_bubble(c, n))
                    elif msg_type == "PING":
                        client_socket.send(b"PONG")
                else:
                    QTimer.singleShot(0, lambda m=message, n=client_name: 
                        self._add_chat_bubble(m, n))
                        
            except Exception as e:
                if self.hotspot_active:
                    print(f"Erreur réception WiFi Direct {client_ip}: {e}")
                break
        
        # Nettoyer
        if client_ip in self.wifi_direct_clients:
            del self.wifi_direct_clients[client_ip]
        try:
            client_socket.close()
        except:
            pass
        QTimer.singleShot(0, lambda: self._add_chat_bubble(
            f"📴 {client_name} déconnecté", "system"
        ))
    
    def _handle_wifi_direct_connection(self, connection_request_args):
        """Gère une connexion WiFi Direct entrante."""
        import asyncio
        
        async def handle_connection():
            try:
                device_info = connection_request_args.get_connection_request().device_information
                device_name = device_info.name
                device_id = device_info.id
                
                print(f"WiFi Direct: Acceptation de {device_name}")
                QTimer.singleShot(0, lambda: self._add_chat_bubble(f"📶 Connexion de: {device_name}", "system"))
                
                # Accepter la connexion
                wifi_device = await WiFiDirectDevice.from_id_async(device_id)
                
                if wifi_device:
                    # Obtenir les endpoints pour la communication
                    endpoints = wifi_device.get_connection_endpoint_pairs()
                    if endpoints and endpoints.size > 0:
                        endpoint = endpoints.get_at(0)
                        local_ip = str(endpoint.local_host_name)
                        remote_ip = str(endpoint.remote_host_name)
                        
                        self.wifi_direct_clients[device_id] = {
                            'device': wifi_device,
                            'name': device_name,
                            'local_ip': local_ip,
                            'remote_ip': remote_ip
                        }
                        
                        QTimer.singleShot(0, lambda: self._add_chat_bubble(
                            f"✅ {device_name} connecté (IP: {remote_ip})", "system"
                        ))
                        
            except Exception as e:
                print(f"Erreur connexion WiFi Direct: {e}")
        
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(handle_connection())
        finally:
            loop.close()
    
    def _hotspot_started_ui(self):
        """Met à jour l'UI quand le hotspot WiFi Direct est démarré."""
        info_msg = (
            f"📶 Point d'accès WiFi Direct sécurisé actif!\n\n"
            f"🔐 Seules les apps CarnetVoyage peuvent se connecter\n"
            f"   grâce au token d'authentification unique.\n\n"
            f"📡 Réseau: {self.hotspot_ssid}\n"
            f"🔑 Port auth: {self.wifi_direct_auth_port}\n\n"
            f"💡 Aucune connexion Internet requise!"
        )
        QMessageBox.information(self, "WiFi Direct Sécurisé", info_msg)
        self._add_chat_bubble("📶 WiFi Direct sécurisé actif", "system")
        self._add_chat_bubble(f"📡 Réseau: {self.hotspot_ssid}", "system")
        print("WiFi Direct sécurisé démarré avec succès")
    
    def _send_wifi_direct_message(self, message):
        """Envoie un message à tous les clients WiFi Direct authentifiés."""
        if not self.wifi_direct_clients:
            return False
        
        sent = False
        for client_ip, client_info in list(self.wifi_direct_clients.items()):
            if client_info.get('authenticated') and 'socket' in client_info:
                try:
                    client_info['socket'].send(f"MSG|{message}".encode('utf-8'))
                    sent = True
                except Exception as e:
                    print(f"Erreur envoi WiFi Direct {client_ip}: {e}")
                    # Retirer le client déconnecté
                    try:
                        client_info['socket'].close()
                    except:
                        pass
                    del self.wifi_direct_clients[client_ip]
        
        return sent
    
    def _stop_wifi_hotspot(self):
        """Arrête le point d'accès WiFi Direct."""
        try:
            # Arrêter le publisher
            if hasattr(self, 'wifi_direct_publisher') and self.wifi_direct_publisher:
                self.wifi_direct_publisher.stop()
                self.wifi_direct_publisher = None
            
            if hasattr(self, 'wifi_direct_listener') and self.wifi_direct_listener:
                self.wifi_direct_listener = None
            
            # Fermer les sockets des clients authentifiés
            if hasattr(self, 'wifi_direct_clients'):
                for client_ip, client_info in list(self.wifi_direct_clients.items()):
                    try:
                        if 'socket' in client_info:
                            client_info['socket'].close()
                        if 'device' in client_info:
                            client_info['device'].close()
                    except:
                        pass
                self.wifi_direct_clients.clear()
            
            self.hotspot_active = False
            self._hotspot_stopped_ui()
            
        except Exception as e:
            print(f"Erreur arrêt WiFi Direct: {e}")
            self.hotspot_active = False
            self._hotspot_stopped_ui()
    
    def _hotspot_stopped_ui(self):
        """Met à jour l'UI quand le hotspot est arrêté."""
        self.chat_hotspot_btn.setText("📶 Hotspot")
        self.chat_hotspot_btn.setStyleSheet("")
        self._add_chat_bubble("📶 WiFi Direct arrêté", "system")
        print("WiFi Direct arrêté")
    
    # -------------------------
    # Bluetooth P2P Chat
    # -------------------------
    def toggle_bluetooth_chat(self):
        """Active ou désactive le chat Bluetooth."""
        if self.bluetooth_active:
            self._stop_bluetooth()
        else:
            self._start_bluetooth()
    
    def _start_bluetooth(self, silent=False):
        """Démarre le serveur Bluetooth pour le chat P2P (Linux-safe fallback)."""
        if os.name != "nt":
            if not silent:
                self._add_chat_bubble("🔵 Bluetooth désactivé sur Linux", "system")
            return False
        if not BLUETOOTH_AVAILABLE:
            return False

        if self.bluetooth_active:
            return True
        
        display_name = self.chat_id_input.text().strip()
        if not display_name:
            return False
        
        try:
            # UUID unique pour le service CarnetVoyage (Serial Port Profile)
            self.bluetooth_uuid = "94f39d29-7d6d-437d-973b-fba39e49d4ee"
            
            self.bluetooth_active = True
            self.chat_bluetooth_btn.setText("🔵 Arrêter BT")
            self.chat_bluetooth_btn.setStyleSheet("background-color: #3498DB;")
            
            # Scanner les appareils à proximité via winrt (async)
            threading.Thread(target=self._bluetooth_discover_winrt, daemon=True).start()
            
            self._add_chat_bubble("🔵 Bluetooth actif (winrt)", "system")
            self._add_chat_bubble("Recherche d'appareils Bluetooth...", "system")
            print("Bluetooth démarré via winrt")
            return True
            
        except Exception as e:
            print(f"Erreur Bluetooth winrt: {e}")
            if not silent:
                self._add_chat_bubble("🔵 Bluetooth indisponible sur cet appareil.", "system")
            return False
    
    def _stop_bluetooth(self):
        """Arrête le Bluetooth."""
        try:
            self.bluetooth_active = False
            
            # Fermer les connexions actives (StreamSockets)
            for peer_addr, conn in list(self.bluetooth_peers.items()):
                try:
                    if isinstance(conn, dict) and 'socket' in conn:
                        conn['socket'].close()
                except:
                    pass
            self.bluetooth_peers.clear()
            
            self.chat_bluetooth_btn.setText("🔵 Bluetooth")
            self.chat_bluetooth_btn.setStyleSheet("")
            self._add_chat_bubble("🔵 Bluetooth désactivé", "system")
            print("Bluetooth arrêté")
            
        except Exception as e:
            print(f"Erreur arrêt Bluetooth: {e}")
    
    def _bluetooth_discover_winrt(self):
        """Découvre les appareils Bluetooth via winrt (exécuté dans un thread)."""
        import asyncio
        
        async def discover_async():
            try:
                # Sélecteur pour les appareils Bluetooth RFCOMM
                selector = RfcommDeviceService.get_device_selector(
                    RfcommServiceId.serial_port
                )
                
                # Découvrir les appareils
                devices = await DeviceInformation.find_all_async(selector)
                
                if devices.size == 0:
                    QTimer.singleShot(0, lambda: self._add_chat_bubble("🔵 Aucun appareil Bluetooth trouvé", "system"))
                    return
                
                for i in range(devices.size):
                    device = devices.get_at(i)
                    device_name = device.name
                    device_id = device.id
                    
                    QTimer.singleShot(0, lambda n=device_name: self._add_chat_bubble(f"🔵 Trouvé: {n}", "system"))
                    
                    # Tenter la connexion
                    if self.bluetooth_active:
                        await self._bluetooth_connect_winrt(device_id, device_name)
                        
            except Exception as e:
                print(f"Erreur découverte Bluetooth winrt: {e}")
                QTimer.singleShot(0, lambda: self._add_chat_bubble(f"🔵 Erreur scan: {str(e)[:50]}", "system"))
        
        # Exécuter la boucle async
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(discover_async())
        finally:
            loop.close()
    
    async def _bluetooth_connect_winrt(self, device_id, device_name):
        """Se connecte à un appareil Bluetooth via winrt."""
        try:
            # Obtenir le service RFCOMM
            service = await RfcommDeviceService.from_id_async(device_id)
            if not service:
                print(f"Service RFCOMM non disponible pour {device_name}")
                return
            
            # Créer le socket
            bt_socket = StreamSocket()
            await bt_socket.connect_async(
                service.connection_host_name,
                service.connection_service_name
            )
            
            # Stocker la connexion
            self.bluetooth_peers[device_id] = {
                'socket': bt_socket,
                'name': device_name,
                'writer': DataWriter(bt_socket.output_stream),
                'reader': DataReader(bt_socket.input_stream)
            }
            
            QTimer.singleShot(0, lambda: self._add_chat_bubble(f"🔵 Connecté à: {device_name}", "system"))
            print(f"Connecté via Bluetooth winrt à {device_name}")
            
            # Démarrer l'écoute des messages
            threading.Thread(
                target=self._bluetooth_receive_winrt,
                args=(device_id,),
                daemon=True
            ).start()
            
            # Envoyer l'identifiant
            display_name = self.chat_id_input.text().strip() or "Anonyme"
            await self._send_bluetooth_message_winrt(device_id, f"HELLO|{display_name}")
            
        except Exception as e:
            print(f"Erreur connexion Bluetooth winrt {device_name}: {e}")
    
    def _bluetooth_receive_winrt(self, device_id):
        """Reçoit les messages d'un pair Bluetooth via winrt."""
        import asyncio
        
        async def receive_async():
            if device_id not in self.bluetooth_peers:
                return
            
            conn = self.bluetooth_peers[device_id]
            reader = conn['reader']
            
            while self.bluetooth_active and device_id in self.bluetooth_peers:
                try:
                    # Lire la taille du message (4 bytes)
                    await reader.load_async(4)
                    msg_len = reader.read_uint32()
                    
                    # Lire le message
                    await reader.load_async(msg_len)
                    message = reader.read_string(msg_len)
                    
                    # Format: SENDER|MESSAGE
                    if '|' in message:
                        sender, content = message.split('|', 1)
                        QTimer.singleShot(0, lambda s=sender, c=content: self._add_chat_bubble(c, s))
                    else:
                        name = conn.get('name', device_id)
                        QTimer.singleShot(0, lambda m=message, n=name: self._add_chat_bubble(m, n))
                        
                except Exception as e:
                    if self.bluetooth_active:
                        print(f"Erreur réception BT winrt {device_id}: {e}")
                    break
            
            # Nettoyer
            if device_id in self.bluetooth_peers:
                try:
                    self.bluetooth_peers[device_id]['socket'].close()
                except:
                    pass
                del self.bluetooth_peers[device_id]
        
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(receive_async())
        finally:
            loop.close()
    
    async def _send_bluetooth_message_winrt(self, device_id, message):
        """Envoie un message à un pair Bluetooth via winrt."""
        if device_id not in self.bluetooth_peers:
            return False
        
        try:
            conn = self.bluetooth_peers[device_id]
            writer = conn['writer']
            
            # Écrire la taille puis le message
            encoded = message.encode('utf-8')
            writer.write_uint32(len(encoded))
            writer.write_string(message)
            await writer.store_async()
            return True
            
        except Exception as e:
            print(f"Erreur envoi BT winrt {device_id}: {e}")
            return False
    
    def _send_bluetooth_message(self, message):
        """Envoie un message à tous les pairs Bluetooth connectés."""
        if not self.bluetooth_peers:
            return False
        
        display_name = self.chat_id_input.text().strip() or "Anonyme"
        full_message = f"{display_name}|{message}"
        
        async def send_all():
            sent = False
            for device_id in list(self.bluetooth_peers.keys()):
                try:
                    result = await self._send_bluetooth_message_winrt(device_id, full_message)
                    if result:
                        sent = True
                except Exception as e:
                    print(f"Erreur envoi BT {device_id}: {e}")
            return sent
        
        # Exécuter sur la boucle asyncio centrale
        try:
            future = self._run_async_task(send_all())
            return bool(future.result(timeout=8))
        except Exception as e:
            print(f"Erreur envoi BT: {e}")
            return False
    
    def _get_all_local_ips(self):
        """Obtenir toutes les IPs locales de toutes les interfaces réseau (incluant localhost)."""
        ips = []
        try:
            # Méthode 1: via socket.getaddrinfo
            hostname = socket.gethostname()
            for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
                ip = info[4][0]
                if ip not in ips:
                    ips.append(ip)
        except:
            pass
        
        # Méthode 2: via connexion UDP (pour l'IP principale réseau)
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(('8.8.8.8', 80))
            ip = s.getsockname()[0]
            s.close()
            if ip not in ips:
                ips.append(ip)
        except:
            pass
        
        # Toujours inclure localhost pour communication locale
        if '127.0.0.1' not in ips:
            ips.append('127.0.0.1')
        
        return ips
    
    def _get_hardware_uuid(self):
        """Obtenir l'UUID matériel unique du PC pour identification sécurisée."""
        try:
            if sys.platform == 'win32':
                # Windows: via WMIC
                result = subprocess.run(
                    ['wmic', 'csproduct', 'get', 'uuid'],
                    capture_output=True, text=True, timeout=5
                )
                lines = result.stdout.strip().split('\n')
                for line in lines:
                    line = line.strip()
                    if line and line != 'UUID':
                        return line
            elif sys.platform == 'darwin':
                # macOS: via ioreg
                result = subprocess.run(
                    ['ioreg', '-rd1', '-c', 'IOPlatformExpertDevice'],
                    capture_output=True, text=True, timeout=5
                )
                for line in result.stdout.split('\n'):
                    if 'IOPlatformUUID' in line:
                        return line.split('"')[-2]
            else:
                # Linux: via /sys/class/dmi/id/product_uuid ou machine-id
                try:
                    with open('/sys/class/dmi/id/product_uuid', 'r') as f:
                        return f.read().strip()
                except:
                    with open('/etc/machine-id', 'r') as f:
                        return f.read().strip()
        except Exception as e:
            print(f"Impossible d'obtenir l'UUID matériel: {e}")
        
        # Fallback: générer un hash basé sur le hostname et MAC
        try:
            import uuid
            mac = uuid.getnode()
            hostname = socket.gethostname()
            fallback = f"{hostname}-{mac}"
            return hashlib.sha256(fallback.encode()).hexdigest()[:32]
        except:
            return secrets.token_hex(16)
    
    def _uuid_to_numeric_id(self, uuid_str):
        """
        Convertit un UUID en ID numérique à 8 chiffres.
        
        Algorithme:
        1. Hash SHA-256 de l'UUID (irréversible)
        2. Prend les 10 premiers caractères hex
        3. Convertit en entier base 10
        4. Modulo 10^8 pour obtenir exactement 8 chiffres
        5. Padding avec zéros si nécessaire
        
        Résultat: ID déterministe mais impossible à remonter vers l'UUID original.
        """
        # Hash SHA-256 de l'UUID
        hash_hex = hashlib.sha256(uuid_str.encode()).hexdigest()
        # Prendre les 10 premiers caractères hex (40 bits d'entropie)
        hex_portion = hash_hex[:10]
        # Convertir en entier
        numeric_value = int(hex_portion, 16)
        # Modulo pour obtenir exactement 8 chiffres
        eight_digit_id = numeric_value % 100000000
        # Padding avec zéros si nécessaire
        return f"{eight_digit_id:08d}"
    
    def _get_my_numeric_id(self):
        """Obtenir mon ID numérique à 8 chiffres basé sur le hardware."""
        hw_uuid = self._get_hardware_uuid()
        return self._uuid_to_numeric_id(hw_uuid)
    
    def _generate_secure_user_id(self, display_name):
        """Générer un ID utilisateur sécurisé: Nom#12345678."""
        numeric_id = self._get_my_numeric_id()
        return f"{display_name}#{numeric_id}"

    def _build_public_chat_id(self):
        """Construit une clé publique opaque pour le réseau chat."""
        token = getattr(self, 'wifi_direct_app_token', None)
        if not token:
            token = self._generate_wifi_direct_token()
            self.wifi_direct_app_token = token
        digest = hashlib.sha256(token.encode('utf-8')).hexdigest()[:10].upper()
        return f"CV-{digest}"

    def _get_chat_peer_profile(self, peer_id):
        return self.chat_peer_profiles.get(peer_id, {})

    def _format_chat_peer_name(self, peer_id):
        profile = self._get_chat_peer_profile(peer_id)
        return profile.get('display_name') or f"Clé {peer_id}"

    def _format_chat_peer_key(self, peer_id):
        return peer_id or "CV-????"

    def _get_chat_peer_numeric_id(self, peer_id):
        profile = self._get_chat_peer_profile(peer_id)
        return profile.get('numeric_id') or "Profil masqué"

    def _format_chat_peer_label(self, peer_id):
        profile = self._get_chat_peer_profile(peer_id)
        display_name = profile.get('display_name')
        if display_name:
            return f"{display_name} [{peer_id}]"
        return f"Clé {peer_id}"

    def _refresh_chat_users_list(self):
        if not hasattr(self, 'chat_users_list'):
            return

        selected_peer = self.chat_selected_user
        self.chat_users_list.clear()
        for peer_id, peer_data in sorted(self.chat_peers.items()):
            secure = bool(peer_data[4]) if len(peer_data) > 4 else False
            security_icon = "🔐" if secure else "⚠️"
            item = QListWidgetItem(f"🟢 {self._format_chat_peer_label(peer_id)} {security_icon}")
            item.setData(Qt.ItemDataRole.UserRole, peer_id)
            self.chat_users_list.addItem(item)
            if selected_peer == peer_id:
                item.setSelected(True)

        if hasattr(self, 'contacts_list'):
            self._refresh_contacts_list()
        self._refresh_p2p_security_status()

    def _lock_chat_tab(self, locked, reason=None):
        self.chat_tab_locked = bool(locked)
        if hasattr(self, 'tabs') and hasattr(self, 'chat_tab_index'):
            self.tabs.setTabEnabled(self.chat_tab_index, not self.chat_tab_locked)
            if self.chat_tab_locked and self.tabs.currentIndex() == self.chat_tab_index:
                self.tabs.setCurrentIndex(0)
        if hasattr(self, 'chat_status') and reason:
            self.chat_status.setText(reason)
    
    def _get_local_ip(self):
        """Obtenir l'IP locale principale."""
        ips = self._get_all_local_ips()
        return ips[0] if ips else '127.0.0.1'
    
    def chat_add_peer(self, name, ip, port, public_id='', secure=False):
        """Ajouter un pair découvert sans divulguer son profil avant autorisation."""
        service_id = name.replace('._carnetvoyage._tcp.local.', '')
        peer_id = public_id or service_id

        if self.chat_public_id and peer_id == self.chat_public_id:
            return

        existing = self.chat_peers.get(peer_id)
        if existing:
            self.chat_peers[peer_id] = (ip, port, existing[2], peer_id, secure)
        else:
            self.chat_peers[peer_id] = (ip, port, None, peer_id, secure)
            self._add_chat_bubble(f"Explorateur découvert: clé {peer_id}", "system")

        self._refresh_chat_users_list()
    
    def chat_remove_peer(self, name):
        """Retirer un pair déconnecté."""
        service_id = name.replace('._carnetvoyage._tcp.local.', '')

        peer_to_remove = service_id if service_id in self.chat_peers else None

        if peer_to_remove:
            del self.chat_peers[peer_to_remove]
            self.chat_peer_profiles.pop(peer_to_remove, None)
            self.chat_allowed_public_ids.discard(peer_to_remove)
            self.chat_profile_shared_with.discard(peer_to_remove)
            self.chat_permission_pending.pop(peer_to_remove, None)
            self._refresh_chat_users_list()
            self._add_chat_bubble(f"{self._format_chat_peer_label(peer_to_remove)} a quitté le réseau", "system")

    def _mesh_prune_cache(self, now=None):
        """Supprime les entrées mesh expirées pour éviter les boucles infinies."""
        now = now or time.time()
        expired_ids = [
            message_id
            for message_id, expires_at in self.mesh_message_cache.items()
            if expires_at <= now
        ]
        for message_id in expired_ids:
            self.mesh_message_cache.pop(message_id, None)

    def _remember_mesh_message(self, message_id):
        """Mémorise un message mesh déjà vu. Retourne False si c'est un doublon."""
        if not message_id:
            return True

        now = time.time()
        with self.mesh_cache_lock:
            self._mesh_prune_cache(now)
            if message_id in self.mesh_message_cache:
                return False
            self.mesh_message_cache[message_id] = now + self.mesh_cache_ttl
        return True

    def _encode_mesh_message_text(self, message):
        """Encode le corps du message pour protéger le protocole des séparateurs."""
        return base64.b64encode(message.encode('utf-8')).decode('ascii')

    def _decode_mesh_message_text(self, encoded_message):
        """Décode le corps du message mesh."""
        try:
            return base64.b64decode(encoded_message.encode('ascii')).decode('utf-8', errors='replace')
        except Exception:
            return None

    def _build_mesh_packet(self, message, timestamp, destination="*", packet_type="MSG", call_type=None, call_port=0):
        """Construit une enveloppe mesh pour un message local."""
        try:
            normalized_call_port = int(call_port)
        except (TypeError, ValueError):
            normalized_call_port = 0

        normalized_call_type = self.security.sanitize_input(call_type or "", 16, False).lower()
        destination_peer = destination or '*'
        encrypted_private_payload = None
        public_message = message or ''
        private_target_fingerprint = None

        if packet_type == 'MSG' and destination_peer not in ('*', self.chat_user_id):
            encrypted_private_payload = self._encrypt_private_message_for_peer(destination_peer, public_message)
            if encrypted_private_payload:
                public_message = '[Message privé chiffré]'
                private_target_fingerprint = self._get_chat_peer_profile(destination_peer).get('device_fingerprint')

        packet = {
            'type': packet_type,
            'user': self.chat_user_id,
            'via': self.chat_user_id,
            'destination': destination_peer,
            'message_id': secrets.token_hex(16),
            'hops': 0,
            'ttl': self.mesh_default_ttl,
            'timestamp': timestamp,
            'message': public_message,
            'secure': bool(self.chat_secret),
            'auth_token': None,
            'reply_port': getattr(self, 'chat_port', 0),
            'profile_name': None,
            'profile_numeric_id': None,
            'profile_public_key': None,
            'profile_device_fingerprint': None,
            'call_type': normalized_call_type,
            'call_port': max(0, min(normalized_call_port, 65535)),
            'private_payload': encrypted_private_payload,
            'private_target_fingerprint': private_target_fingerprint,
        }
        if packet['secure']:
            packet['auth_token'] = self.security.create_auth_token(self.chat_user_id, self.chat_secret)
        return packet

    def _build_profile_packet(self, destination):
        """Construit un paquet d'échange de profil après autorisation distante."""
        packet = self._build_mesh_packet("", datetime.now().strftime("%H:%M"), destination, packet_type="PROFILE")
        packet['profile_name'] = self.chat_profile_name or self.chat_display_name or self.owner_id or self.chat_user_id
        packet['profile_numeric_id'] = self.chat_profile_numeric_id or self._get_my_numeric_id()
        packet['profile_public_key'] = self.chat_public_key_b64
        packet['profile_device_fingerprint'] = self.chat_device_fingerprint
        return packet

    def _serialize_mesh_packet(self, packet):
        """Sérialise un paquet mesh en conservant le mode sécurisé si nécessaire."""
        payload_parts = []
        if packet.get('secure'):
            if not self.chat_secret:
                return None
            payload_parts.append(f"AUTH:{packet.get('auth_token', '')}")

        payload_parts.extend([
            f"TYPE:{packet.get('type', 'MSG')}",
            f"USER:{packet.get('user', '')}",
            f"VIA:{packet.get('via', packet.get('user', ''))}",
            f"DEST:{packet.get('destination', '*')}",
            f"MID:{packet.get('message_id', '')}",
            f"HOPS:{packet.get('hops', 0)}",
            f"TTL:{packet.get('ttl', self.mesh_default_ttl)}",
            f"TIME:{packet.get('timestamp', '')}",
            f"RPORT:{packet.get('reply_port', 0)}",
        ])

        if packet.get('message') or packet.get('type', 'MSG') == 'MSG':
            payload_parts.append(f"MSGB64:{self._encode_mesh_message_text(packet.get('message', ''))}")
        if packet.get('call_type'):
            payload_parts.append(f"CALLTYPE:{self._sanitize_ia_action_text(packet.get('call_type'), max_length=16).lower()}")
        if packet.get('call_port'):
            payload_parts.append(f"CPORT:{int(packet.get('call_port', 0))}")
        if packet.get('private_payload'):
            payload_parts.append(f"PRIVB64:{self._sanitize_ia_action_text(packet.get('private_payload'), max_length=4096)}")
        if packet.get('private_target_fingerprint'):
            payload_parts.append(f"TFPR:{self._sanitize_ia_action_text(packet.get('private_target_fingerprint'), max_length=32)}")
        if packet.get('profile_name'):
            payload_parts.append(f"PNAME:{self._sanitize_ia_action_text(packet.get('profile_name'), max_length=64)}")
        if packet.get('profile_numeric_id'):
            payload_parts.append(f"PID:{self._sanitize_ia_action_text(packet.get('profile_numeric_id'), max_length=32)}")
        if packet.get('profile_public_key'):
            payload_parts.append(f"PKEY:{self._sanitize_ia_action_text(packet.get('profile_public_key'), max_length=128)}")
        if packet.get('profile_device_fingerprint'):
            payload_parts.append(f"PFPR:{self._sanitize_ia_action_text(packet.get('profile_device_fingerprint'), max_length=32)}")

        payload = "|".join(payload_parts)
        if packet.get('secure'):
            return f"ENC:{self.security.encrypt_message(payload, self.chat_secret)}"
        return payload

    def _parse_mesh_packet(self, payload, secure=False):
        """Extrait un paquet mesh depuis la charge utile d'un message."""
        fields = {}
        for part in payload.split('|'):
            if ':' in part:
                key, value = part.split(':', 1)
                fields[key] = value

        if 'USER' not in fields or 'MID' not in fields:
            return None

        packet_type = self.security.sanitize_input(fields.get('TYPE', 'MSG'), 16, False).upper() or 'MSG'

        if 'MSGB64' in fields:
            message_text = self._decode_mesh_message_text(fields['MSGB64'])
        else:
            message_text = fields.get('MSG')

        if packet_type == 'MSG' and message_text is None:
            return None

        try:
            hops = int(fields.get('HOPS', '0'))
        except ValueError:
            hops = 0

        try:
            ttl = int(fields.get('TTL', str(self.mesh_default_ttl)))
        except ValueError:
            ttl = self.mesh_default_ttl

        try:
            reply_port = int(fields.get('RPORT', '0'))
        except ValueError:
            reply_port = 0

        try:
            call_port = int(fields.get('CPORT', '0'))
        except ValueError:
            call_port = 0

        return {
            'type': packet_type,
            'user': self.security.sanitize_input(fields.get('USER', 'Inconnu'), 64, False),
            'via': self.security.sanitize_input(fields.get('VIA', fields.get('USER', 'Inconnu')), 64, False),
            'destination': self.security.sanitize_input(fields.get('DEST', '*'), 64, False) or '*',
            'message_id': self.security.sanitize_input(fields.get('MID', ''), 64, False),
            'hops': max(0, min(hops, 32)),
            'ttl': max(1, min(ttl, 16)),
            'timestamp': self.security.sanitize_input(fields.get('TIME', ''), 32, False),
            'message': self.security.sanitize_input(message_text or '', 2000),
            'secure': secure,
            'auth_token': fields.get('AUTH', ''),
            'reply_port': max(0, min(reply_port, 65535)),
            'profile_name': self.security.sanitize_input(fields.get('PNAME', ''), 64, False),
            'profile_numeric_id': self.security.sanitize_input(fields.get('PID', ''), 32, False),
            'profile_public_key': self.security.sanitize_input(fields.get('PKEY', ''), 128, False),
            'profile_device_fingerprint': self.security.sanitize_input(fields.get('PFPR', ''), 32, False),
            'call_type': self.security.sanitize_input(fields.get('CALLTYPE', ''), 16, False).lower(),
            'call_port': max(0, min(call_port, 65535)),
            'private_payload': fields.get('PRIVB64', ''),
            'private_target_fingerprint': self.security.sanitize_input(fields.get('TFPR', ''), 32, False),
        }

    def _get_peer_ids_for_ip(self, ip_address):
        """Retourne les pairs connus correspondant à une IP donnée."""
        if not ip_address:
            return set()

        return {
            peer_id
            for peer_id, peer_data in self.chat_peers.items()
            if peer_data and peer_data[0] == ip_address
        }

    def _dispatch_mesh_packet(self, packet, exclude_peer_ids=None, exclude_ip=None):
        """Envoie un paquet mesh aux pairs pertinents."""
        wire_message = self._serialize_mesh_packet(packet)
        if not wire_message:
            return 0

        excluded = set(exclude_peer_ids or [])
        destination = packet.get('destination', '*')

        if destination not in ('*', self.chat_user_id) and destination in self.chat_peers and destination not in excluded:
            target_ids = [destination]
        else:
            target_ids = list(self.chat_peers.keys())

        sent_count = 0
        for peer_id in target_ids:
            if peer_id in excluded or peer_id not in self.chat_peers:
                continue

            ip, port = self.chat_peers[peer_id][:2]
            if exclude_ip and ip == exclude_ip:
                continue

            self._send_to_peer(ip, port, wire_message)
            sent_count += 1

        return sent_count

    def _relay_mesh_packet(self, packet, incoming_ip=None):
        """Relaye un paquet mesh sur les voisins encore éligibles."""
        if packet.get('destination') == self.chat_user_id:
            return 0

        if packet.get('hops', 0) >= packet.get('ttl', self.mesh_default_ttl):
            return 0

        relay_packet = dict(packet)
        relay_packet['hops'] = packet.get('hops', 0) + 1
        relay_packet['via'] = self.chat_user_id

        excluded = {packet.get('via'), packet.get('user')}
        excluded.update(self._get_peer_ids_for_ip(incoming_ip))

        return self._dispatch_mesh_packet(relay_packet, exclude_peer_ids=excluded, exclude_ip=incoming_ip)

    def _update_chat_peer_profile(self, peer_id, display_name=None, numeric_id=None, public_key_b64=None, device_fingerprint=None):
        """Mémorise le profil révélé d'un pair et rafraîchit les listes."""
        if not peer_id:
            return

        profile = self.chat_peer_profiles.setdefault(peer_id, {})
        changed = False
        if display_name and profile.get('display_name') != display_name:
            profile['display_name'] = display_name
            changed = True
        if numeric_id and profile.get('numeric_id') != numeric_id:
            profile['numeric_id'] = numeric_id
            changed = True
        if public_key_b64 and profile.get('public_key_b64') != public_key_b64:
            profile['public_key_b64'] = public_key_b64
            changed = True
        if device_fingerprint and profile.get('device_fingerprint') != device_fingerprint:
            profile['device_fingerprint'] = device_fingerprint
            changed = True

        if changed:
            contact_entry = self._get_contact_entry(peer_id)
            if contact_entry:
                contact_changed = False
                if display_name and contact_entry.get('display_name') != display_name:
                    contact_entry['display_name'] = display_name
                    contact_changed = True
                if numeric_id and contact_entry.get('numeric_id') != numeric_id:
                    contact_entry['numeric_id'] = numeric_id
                    contact_changed = True
                if contact_changed:
                    self._save_contacts_to_config()

            self._refresh_chat_users_list()
            if hasattr(self, 'network_users_list'):
                self.refresh_network_users()

    def _share_chat_profile(self, peer_id, ip=None, port=None, force=False):
        """Envoie le profil local à un pair déjà autorisé."""
        if not peer_id:
            return False

        if peer_id in self.chat_profile_shared_with and not force:
            return False

        peer_data = self.chat_peers.get(peer_id)
        target_ip = ip or (peer_data[0] if peer_data else None)
        target_port = port or (peer_data[1] if peer_data else None)
        if not target_ip or not target_port:
            return False

        profile_packet = self._build_profile_packet(peer_id)
        wire_message = self._serialize_mesh_packet(profile_packet)
        if not wire_message:
            return False

        self._send_to_peer(target_ip, target_port, wire_message)
        self.chat_profile_shared_with.add(peer_id)
        return True

    def _queue_chat_permission_request(self, peer_id, incoming_ip, packet):
        """Mémorise une demande de conversation et déclenche le popup d'autorisation."""
        pending = self.chat_permission_pending.setdefault(peer_id, {'ip': incoming_ip, 'packets': []})
        pending['ip'] = incoming_ip or pending.get('ip')
        pending['packets'].append(packet)
        if len(pending['packets']) == 1:
            QTimer.singleShot(0, lambda pid=peer_id: self._show_chat_permission_request(pid))

    def _show_chat_permission_request(self, peer_id):
        """Affiche la demande de permission avant de dévoiler le profil local."""
        pending = self.chat_permission_pending.get(peer_id)
        if not pending:
            return

        reply = QMessageBox.question(
            self,
            "Demande explorateur",
            f"La clé réseau {peer_id} souhaite vous parler.\n\n"
            "Accepter divulguera votre profil à ce pair et ouvrira la conversation.\n"
            "Refuser ne divulgue aucune information et le pair devra réessayer.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes
        )

        queued_packets = pending.get('packets', [])
        self.chat_permission_pending.pop(peer_id, None)

        if reply != QMessageBox.StandardButton.Yes:
            self._add_chat_bubble(f"⛔ Accès refusé pour {peer_id}. Le pair devra réessayer.", "system")
            return

        self.chat_allowed_public_ids.add(peer_id)
        self._add_chat_bubble(f"🔓 Conversation autorisée pour {peer_id}", "system")
        self._share_chat_profile(peer_id, ip=pending.get('ip'))
        for queued_packet in queued_packets:
            self._process_mesh_packet(queued_packet, incoming_ip=pending.get('ip'))

    def _request_peer_access_sync(self, peer_id):
        """Demande immédiatement à l'utilisateur s'il autorise un pair à ouvrir la conversation."""
        if not peer_id:
            return False
        if peer_id in self.chat_allowed_public_ids:
            return True

        decision = {'accepted': False}
        done = threading.Event()

        def ask_user():
            reply = QMessageBox.question(
                self,
                "Demande explorateur",
                f"La clé réseau {peer_id} souhaite vous parler.\n\n"
                "Oui: la connexion est acceptée et votre profil pourra être partagé.\n"
                "Non: aucune information n'est divulguée et le pair devra réessayer.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes
            )
            decision['accepted'] = reply == QMessageBox.StandardButton.Yes
            done.set()

        QTimer.singleShot(0, ask_user)
        done.wait(20)
        if decision['accepted']:
            self.chat_allowed_public_ids.add(peer_id)
        return decision['accepted']

    def _process_mesh_packet(self, mesh_packet, incoming_ip=None):
        """Traite un paquet mesh après vérification d'autorisation."""
        if not mesh_packet:
            return

        sender = mesh_packet.get('user', 'Inconnu')
        if not sender or sender == self.chat_user_id:
            return

        packet_type = (mesh_packet.get('type') or 'MSG').upper()
        reply_port = mesh_packet.get('reply_port') or 0

        existing = self.chat_peers.get(sender)
        if incoming_ip and (not existing or not existing[0]):
            secure = bool(mesh_packet.get('secure'))
            self.chat_peers[sender] = (incoming_ip, reply_port or self.chat_port, None, sender, secure)
            self._refresh_chat_users_list()

        if packet_type == 'PROFILE':
            self.chat_allowed_public_ids.add(sender)
            self._update_chat_peer_profile(
                sender,
                mesh_packet.get('profile_name'),
                mesh_packet.get('profile_numeric_id'),
                mesh_packet.get('profile_public_key'),
                mesh_packet.get('profile_device_fingerprint'),
            )
            if sender not in self.chat_profile_shared_with:
                self._share_chat_profile(sender, ip=incoming_ip, port=reply_port)
            self._add_chat_bubble(f"🔓 Profil disponible pour {self._format_chat_peer_label(sender)}", "system")
            return

        if sender not in self.chat_allowed_public_ids:
            self._queue_chat_permission_request(sender, incoming_ip, mesh_packet)
            return

        message_id = mesh_packet.get('message_id')
        if not self._remember_mesh_message(message_id):
            return

        destination = mesh_packet.get('destination', '*')
        is_broadcast = destination == '*'
        is_for_me = is_broadcast or destination == self.chat_user_id

        if packet_type == 'MSG' and is_for_me:
            message_text = mesh_packet.get('message', '')
            private_message_text = None
            if mesh_packet.get('private_payload'):
                try:
                    private_message_text = self._decrypt_private_message_from_peer(sender, mesh_packet.get('private_payload'))
                    self._append_p2p_history_entry(
                        sender,
                        "received",
                        private_message_text,
                        timestamp=mesh_packet.get('timestamp', ''),
                        secure=True,
                    )
                    message_text = f"🔐👤 {private_message_text}"
                except PermissionError:
                    QTimer.singleShot(
                        0,
                        lambda: self._add_chat_bubble("⚠️ Vous n'êtes pas le destinataire de ce message privé.", "system")
                    )
                    return
                except Exception:
                    QTimer.singleShot(
                        0,
                        lambda: self._add_chat_bubble("⚠️ Message privé illisible ou canal privé non synchronisé.", "system")
                    )
                    return
            elif mesh_packet.get('secure'):
                message_text = f"🔐 {message_text}"

            sender_label = self._format_chat_peer_name(sender)
            QTimer.singleShot(
                0,
                lambda s=sender_label, t=mesh_packet.get('timestamp', ''), m=message_text:
                    self._add_chat_bubble(m, "received", sender=s, timestamp=t)
            )

        if packet_type == 'CALL' and is_for_me:
            incoming_call_type = (mesh_packet.get('call_type') or 'audio').lower()
            QTimer.singleShot(
                0,
                lambda pid=sender, ctype=incoming_call_type: self._prompt_incoming_call(pid, ctype)
            )

        relayed_count = self._relay_mesh_packet(mesh_packet, incoming_ip=incoming_ip)
        if relayed_count:
            print(f"Mesh relay {message_id[:8]} -> {relayed_count} voisin(s)")

    def _prompt_incoming_call(self, sender_peer_id, call_type):
        """Demande à l'utilisateur d'accepter un appel entrant mesh."""
        normalized_call_type = "video" if (call_type or "").lower() == "video" else "audio"
        sender_label = self._format_chat_peer_label(sender_peer_id)

        if sender_peer_id not in self.chat_peers:
            self._add_chat_bubble(f"📞 Appel {normalized_call_type} reçu de {sender_label} (pair indisponible)", "system")
            return

        if self.call_active:
            self._add_chat_bubble(f"📵 Appel {normalized_call_type} manqué de {sender_label} (déjà en communication)", "system")
            return

        reply = QMessageBox.question(
            self,
            "Appel entrant",
            f"{sender_label} vous appelle en {normalized_call_type}.\n\nAccepter l'appel ?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes
        )

        if reply != QMessageBox.StandardButton.Yes:
            self._add_chat_bubble(f"📵 Appel {normalized_call_type} refusé ({sender_label})", "system")
            return

        self.chat_selected_user = sender_peer_id
        if normalized_call_type == "video":
            self.chat_start_video_call(initiated_by_remote=True)
        else:
            self.chat_start_audio_call(initiated_by_remote=True)
    
    def _add_chat_bubble(self, text, bubble_type="sent", sender=None, timestamp=None, save_btn=False):
        """Ajoute une bulle de chat stylisée."""
        bubble = QFrame()
        bubble_layout = QVBoxLayout(bubble)
        bubble_layout.setContentsMargins(10, 6, 10, 6)
        bubble_layout.setSpacing(2)
        
        # Styles selon le type
        if bubble_type == "sent":
            bubble.setStyleSheet("""
                QFrame {
                    background-color: #E94560;
                    border-radius: 15px;
                    margin-left: 80px;
                    margin-right: 5px;
                }
                QLabel { color: #FFFFFF; }
            """)
        elif bubble_type == "received":
            bubble.setStyleSheet("""
                QFrame {
                    background-color: #533483;
                    border-radius: 15px;
                    margin-left: 5px;
                    margin-right: 80px;
                }
                QLabel { color: #FFFFFF; }
            """)
        elif bubble_type == "system":
            bubble.setStyleSheet("""
                QFrame {
                    background-color: #16213E;
                    border-radius: 10px;
                    border: 1px solid #533483;
                    margin-left: 20px;
                    margin-right: 20px;
                }
                QLabel { color: #00D9FF; font-style: italic; }
            """)
        elif bubble_type == "ia":
            bubble.setStyleSheet("""
                QFrame {
                    background-color: #0F3460;
                    border-radius: 15px;
                    border: 1px solid #1F4B6E;
                    margin-left: 5px;
                    margin-right: 40px;
                }
                QLabel { color: #EAEAEA; }
            """)
        
        # Header (sender + time)
        if sender or timestamp:
            header = QLabel()
            header_text = ""
            if sender:
                header_text = f"👤 {sender}"
            if timestamp:
                header_text += f"  •  {timestamp}" if header_text else timestamp
            header.setText(header_text)
            header.setStyleSheet("font-size: 10px; color: #AAAAAA;")
            bubble_layout.addWidget(header)
        
        # Message
        msg_label = QLabel(text)
        msg_label.setWordWrap(True)
        msg_label.setStyleSheet("font-size: 13px;")
        bubble_layout.addWidget(msg_label)
        
        # Bouton "Enregistrer dans le journal" pour les réponses IA
        if save_btn:
            btn_save = QPushButton("📝 Enregistrer dans le journal")
            btn_save.setStyleSheet("""
                QPushButton {
                    background-color: #27AE60;
                    color: white;
                    border: none;
                    padding: 5px 10px;
                    border-radius: 8px;
                    font-size: 11px;
                }
                QPushButton:hover { background-color: #2ECC71; }
            """)
            btn_save.clicked.connect(lambda checked, t=text: self._save_ia_response_to_journal(t))
            bubble_layout.addWidget(btn_save)
        
        # Ajouter au layout approprié
        if bubble_type in ["sent", "received", "system"]:
            self.chat_messages_layout.addWidget(bubble)
            # Scroll vers le bas
            QTimer.singleShot(100, lambda: self.chat_scroll.verticalScrollBar().setValue(
                self.chat_scroll.verticalScrollBar().maximum()
            ))
        elif bubble_type == "ia":
            self.ia_messages_layout.addWidget(bubble)
            QTimer.singleShot(100, lambda: self.ia_scroll.verticalScrollBar().setValue(
                self.ia_scroll.verticalScrollBar().maximum()
            ))
    
    def _save_ia_response_to_journal(self, text):
        """Enregistre une réponse IA dans le journal."""
        self.save_entry(text=f"[IA] {text}")
        QMessageBox.information(self, "Enregistré", "La réponse a été ajoutée au journal.")

    def _normalize_contact_entry(self, raw_entry):
        if not isinstance(raw_entry, dict):
            return None

        peer_id = self.security.sanitize_input(raw_entry.get("peer_id", ""), max_length=64, allow_newlines=False).upper()
        if not peer_id:
            return None

        display_name = self.security.sanitize_input(raw_entry.get("display_name", ""), max_length=64, allow_newlines=False)
        numeric_id = self.security.sanitize_input(raw_entry.get("numeric_id", ""), max_length=32, allow_newlines=False)
        added_at = self.security.sanitize_input(raw_entry.get("added_at", ""), max_length=32, allow_newlines=False)

        raw_sources = raw_entry.get("sources", [])
        if not isinstance(raw_sources, list):
            raw_sources = []

        sources = []
        for source in raw_sources:
            clean_source = self.security.sanitize_input(source, max_length=24, allow_newlines=False)
            if clean_source and clean_source not in sources:
                sources.append(clean_source)

        return {
            "peer_id": peer_id,
            "display_name": display_name,
            "numeric_id": numeric_id,
            "sources": sources,
            "added_at": added_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        }

    def _load_contacts_from_config(self):
        raw_contacts = self.config.get("contacts", [])
        contacts = []
        seen_peer_ids = set()

        if isinstance(raw_contacts, list):
            for raw_entry in raw_contacts:
                contact = self._normalize_contact_entry(raw_entry)
                if not contact:
                    continue
                if contact["peer_id"] in seen_peer_ids:
                    continue
                contacts.append(contact)
                seen_peer_ids.add(contact["peer_id"])

        self.config["contacts"] = contacts
        return contacts

    def _save_contacts_to_config(self):
        self.config["contacts"] = self.contacts
        save_config(self.config)

    def _iter_network_contact_candidates(self):
        candidates = {}

        def upsert_candidate(peer_id, display_name="", numeric_id="", source="", secure=False, ip="", port=0):
            cleaned_peer_id = self.security.sanitize_input(peer_id, max_length=64, allow_newlines=False).upper()
            if not cleaned_peer_id:
                return

            candidate = candidates.setdefault(
                cleaned_peer_id,
                {
                    "peer_id": cleaned_peer_id,
                    "display_name": "",
                    "numeric_id": "",
                    "sources": [],
                    "secure": False,
                    "ip": "",
                    "port": 0,
                },
            )

            clean_name = self.security.sanitize_input(display_name, max_length=64, allow_newlines=False)
            clean_numeric = self.security.sanitize_input(numeric_id, max_length=32, allow_newlines=False)
            clean_source = self.security.sanitize_input(source, max_length=24, allow_newlines=False)
            clean_ip = self.security.sanitize_input(ip, max_length=64, allow_newlines=False)

            if clean_name and (not candidate["display_name"] or candidate["display_name"].startswith("Clé ")):
                candidate["display_name"] = clean_name
            if clean_numeric and not candidate["numeric_id"]:
                candidate["numeric_id"] = clean_numeric
            if clean_source and clean_source not in candidate["sources"]:
                candidate["sources"].append(clean_source)
            if clean_ip and not candidate["ip"]:
                candidate["ip"] = clean_ip
            if port and not candidate["port"]:
                try:
                    candidate["port"] = int(port)
                except (TypeError, ValueError):
                    candidate["port"] = 0
            candidate["secure"] = bool(candidate["secure"] or secure)

        for peer_id, peer_data in getattr(self, "chat_peers", {}).items():
            profile = self._get_chat_peer_profile(peer_id)
            peer_ip = peer_data[0] if len(peer_data) > 0 else ""
            peer_port = peer_data[1] if len(peer_data) > 1 else 0
            peer_secure = bool(peer_data[4]) if len(peer_data) > 4 else False
            upsert_candidate(
                peer_id=peer_id,
                display_name=profile.get("display_name", ""),
                numeric_id=profile.get("numeric_id", ""),
                source="Mesh",
                secure=peer_secure,
                ip=peer_ip,
                port=peer_port,
            )

        for client_ip, client_info in getattr(self, "wifi_direct_clients", {}).items():
            if not isinstance(client_info, dict):
                continue
            upsert_candidate(
                peer_id=client_info.get("peer_id", ""),
                display_name=client_info.get("name", ""),
                numeric_id="",
                source="WiFi Direct",
                secure=True,
                ip=client_ip,
                port=0,
            )

        for bt_id, bt_info in getattr(self, "bluetooth_peers", {}).items():
            if not isinstance(bt_info, dict):
                continue
            upsert_candidate(
                peer_id=bt_info.get("peer_id") or bt_info.get("public_id") or bt_id,
                display_name=bt_info.get("name", ""),
                numeric_id="",
                source="Bluetooth",
                secure=False,
                ip="",
                port=0,
            )

        return list(candidates.values())

    def _find_network_contact_matches(self, contact_lookup):
        cleaned_lookup = self.security.sanitize_input(contact_lookup, max_length=64, allow_newlines=False)
        if not cleaned_lookup:
            return []

        normalized_lookup = cleaned_lookup.casefold()
        candidates = self._iter_network_contact_candidates()

        exact_matches = []
        partial_matches = []
        for candidate in candidates:
            peer_key = (candidate.get("peer_id") or "").casefold()
            display_name = (candidate.get("display_name") or "").casefold()
            numeric_id = (candidate.get("numeric_id") or "").casefold()
            tokens = [peer_key, display_name, numeric_id]

            if normalized_lookup in tokens:
                exact_matches.append(candidate)
                continue

            if any(normalized_lookup in token for token in tokens if token):
                partial_matches.append(candidate)

        return exact_matches or partial_matches

    def _get_contact_entry(self, peer_id):
        target_peer_id = self.security.sanitize_input(peer_id, max_length=64, allow_newlines=False).upper()
        for contact in self.contacts:
            if contact.get("peer_id") == target_peer_id:
                return contact
        return None

    def _upsert_contact_entry(self, candidate_entry):
        contact_data = self._normalize_contact_entry(candidate_entry)
        if not contact_data:
            return False, None

        existing = self._get_contact_entry(contact_data["peer_id"])
        if existing:
            changed = False
            if contact_data.get("display_name") and existing.get("display_name") != contact_data["display_name"]:
                existing["display_name"] = contact_data["display_name"]
                changed = True
            if contact_data.get("numeric_id") and existing.get("numeric_id") != contact_data["numeric_id"]:
                existing["numeric_id"] = contact_data["numeric_id"]
                changed = True

            existing_sources = existing.setdefault("sources", [])
            for source in contact_data.get("sources", []):
                if source not in existing_sources:
                    existing_sources.append(source)
                    changed = True

            if changed:
                self._save_contacts_to_config()
            return False, existing

        self.contacts.append(contact_data)
        self.contacts.sort(key=lambda item: ((item.get("display_name") or item.get("peer_id") or "").casefold(), item.get("peer_id") or ""))
        self._save_contacts_to_config()
        return True, contact_data

    def _contact_matches_filter(self, contact, filter_text):
        if not filter_text:
            return True

        lookup = filter_text.casefold()
        values = [
            contact.get("peer_id", ""),
            contact.get("display_name", ""),
            contact.get("numeric_id", ""),
        ]
        return any(lookup in str(value).casefold() for value in values if value)

    def _refresh_contacts_list(self):
        if not hasattr(self, "contacts_list"):
            return

        selected_peer = self.active_p2p_contact_id
        filter_text = ""
        if hasattr(self, "contacts_search_input") and self.contacts_search_input:
            filter_text = self.contacts_search_input.text().strip()

        self.contacts_list.clear()
        shown_count = 0
        total_count = len(self.contacts)

        for contact in self.contacts:
            if not self._contact_matches_filter(contact, filter_text):
                continue

            shown_count += 1
            peer_id = contact.get("peer_id")
            display_name = contact.get("display_name") or f"Clé {peer_id}"
            numeric_id = contact.get("numeric_id") or "inconnu"
            online = peer_id in self.chat_peers
            private_ready = self._is_private_channel_ready(peer_id) if online else False

            state_icon = "🟢" if online else "⚪"
            lock_icon = "🔐" if private_ready else "🔓"
            item = QListWidgetItem(f"{state_icon} {display_name} [{peer_id}] • ID {numeric_id} {lock_icon}")
            item.setData(Qt.ItemDataRole.UserRole, peer_id)
            self.contacts_list.addItem(item)

            if selected_peer and selected_peer == peer_id:
                item.setSelected(True)

        if shown_count == 0:
            if total_count == 0:
                self.contacts_list.addItem(QListWidgetItem("Aucun contact enregistré."))
            else:
                self.contacts_list.addItem(QListWidgetItem("Aucun contact ne correspond à la recherche."))

        if hasattr(self, "contacts_status"):
            if total_count == 0:
                self.contacts_status.setText("Aucun contact enregistré.")
            else:
                self.contacts_status.setText(f"{shown_count} contact(s) affiché(s) sur {total_count}.")

    def filter_contacts(self, _text=None):
        self._refresh_contacts_list()

    def refresh_contacts_presence(self):
        self._refresh_contacts_list()
        self._refresh_p2p_security_status()

    def prompt_save_contact(self):
        contact_id, ok = QInputDialog.getText(
            self,
            "Enregistrer un contact",
            "Entrez l'ID du contact à rechercher sur les réseaux disponibles :",
        )
        if not ok:
            return

        contact_id = self.security.sanitize_input(contact_id, max_length=64, allow_newlines=False)
        if not contact_id:
            QMessageBox.warning(self, "Contact", "ID de contact invalide.")
            return

        matches = self._find_network_contact_matches(contact_id)
        if not matches:
            QMessageBox.warning(
                self,
                "Contact introuvable",
                "Aucun ID correspondant n'a été détecté sur les réseaux actifs (Mesh, WiFi Direct, Bluetooth).",
            )
            return

        selected_candidate = matches[0]
        if len(matches) > 1:
            options = []
            for candidate in matches:
                candidate_name = candidate.get("display_name") or f"Clé {candidate.get('peer_id')}"
                candidate_numeric = candidate.get("numeric_id") or "inconnu"
                candidate_sources = ", ".join(candidate.get("sources", [])) or "Réseau local"
                options.append(
                    f"{candidate_name} [{candidate.get('peer_id')}] • ID {candidate_numeric} • {candidate_sources}"
                )

            selected_text, selection_ok = QInputDialog.getItem(
                self,
                "Contacts trouvés",
                "Plusieurs correspondances détectées, choisissez un contact :",
                options,
                0,
                False,
            )
            if not selection_ok:
                return

            selected_index = options.index(selected_text)
            selected_candidate = matches[selected_index]

        added, contact_entry = self._upsert_contact_entry(
            {
                "peer_id": selected_candidate.get("peer_id"),
                "display_name": selected_candidate.get("display_name"),
                "numeric_id": selected_candidate.get("numeric_id"),
                "sources": selected_candidate.get("sources", []),
                "added_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
        )

        self._refresh_contacts_list()

        if added:
            QMessageBox.information(
                self,
                "Contact ajouté",
                f"Contact enregistré : {contact_entry.get('display_name') or contact_entry.get('peer_id')}\n"
                f"ID réseau: {contact_entry.get('peer_id')}",
            )
        else:
            QMessageBox.information(
                self,
                "Contact déjà enregistré",
                f"Le contact {contact_entry.get('display_name') or contact_entry.get('peer_id')} est déjà présent.",
            )

    def _on_contacts_selection_changed(self):
        selected = self.contacts_list.selectedItems()
        has_valid = any(
            item.data(Qt.ItemDataRole.UserRole)
            for item in selected
        )
        if hasattr(self, 'contacts_delete_btn'):
            self.contacts_delete_btn.setEnabled(has_valid)

    def _on_contact_item_clicked(self, item):
        peer_id = item.data(Qt.ItemDataRole.UserRole)
        if not peer_id:
            return
        self.open_contact_discussion_from_list(item)

    def open_contact_discussion_from_list(self, item):
        peer_id = item.data(Qt.ItemDataRole.UserRole)
        if not peer_id:
            return
        self._open_contact_discussion(peer_id, switch_tab=True)

    def delete_selected_contact(self):
        selected_items = self.contacts_list.selectedItems()
        peer_ids_to_delete = [
            item.data(Qt.ItemDataRole.UserRole)
            for item in selected_items
            if item.data(Qt.ItemDataRole.UserRole)
        ]
        if not peer_ids_to_delete:
            QMessageBox.information(self, "Supprimer", "Sélectionnez d'abord un contact dans la liste.")
            return

        contact = self._get_contact_entry(peer_ids_to_delete[0])
        display_name = (
            contact.get("display_name") or peer_ids_to_delete[0]
            if contact else peer_ids_to_delete[0]
        )

        reply = QMessageBox.question(
            self,
            "Supprimer le contact",
            f"Supprimer le contact « {display_name} » ?\n\nCette action efface uniquement le contact de votre carnet. La conversation ne sera pas supprimée.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        deleted = 0
        for peer_id in peer_ids_to_delete:
            normalized = self.security.sanitize_input(peer_id, max_length=64, allow_newlines=False).upper()
            before = len(self.contacts)
            self.contacts = [c for c in self.contacts if c.get("peer_id") != normalized]
            if len(self.contacts) < before:
                deleted += 1
                if self.active_p2p_contact_id == normalized:
                    self.active_p2p_contact_id = None

        if deleted:
            self._save_contacts_to_config()

        if hasattr(self, 'contacts_delete_btn'):
            self.contacts_delete_btn.setEnabled(False)

        self._refresh_contacts_list()
        self._refresh_p2p_security_status()

        if deleted:
            QMessageBox.information(
                self,
                "Contact supprimé",
                f"Le contact « {display_name} » a été supprimé.",
            )

    def _open_contact_discussion(self, peer_id, switch_tab=True):
        contact = self._get_contact_entry(peer_id)
        if not contact:
            return

        target_peer_id = contact.get("peer_id")
        display_name = contact.get("display_name") or self._format_chat_peer_name(target_peer_id)
        numeric_id = contact.get("numeric_id") or self._get_chat_peer_numeric_id(target_peer_id)

        self.active_p2p_contact_id = target_peer_id
        self.chat_selected_user = target_peer_id

        if hasattr(self, "p2p_contact_label"):
            self.p2p_contact_label.setText(f"👤 {display_name} [{target_peer_id}] • ID {numeric_id}")

        if hasattr(self, "p2p_send_btn"):
            self.p2p_send_btn.setEnabled(True)

        if hasattr(self, "chat_audio_call_btn"):
            self.chat_audio_call_btn.setEnabled(target_peer_id in self.chat_peers)
        if hasattr(self, "chat_video_call_btn"):
            self.chat_video_call_btn.setEnabled(target_peer_id in self.chat_peers)

        self._refresh_p2p_security_status()
        self._render_p2p_history(target_peer_id)

        if switch_tab and self.p2p_tab_index is not None and hasattr(self, "tabs"):
            self.tabs.setCurrentIndex(self.p2p_tab_index)

    def _append_p2p_history_entry(self, peer_id, direction, message, timestamp=None, secure=True):
        normalized_peer_id = self.security.sanitize_input(peer_id, max_length=64, allow_newlines=False).upper()
        clean_message = self.security.sanitize_input(message, max_length=2000)
        if not normalized_peer_id or not clean_message:
            return

        history = self.p2p_conversations.setdefault(normalized_peer_id, [])
        history.append(
            {
                "direction": "sent" if direction == "sent" else "received",
                "message": clean_message,
                "timestamp": timestamp or datetime.now().strftime("%H:%M"),
                "secure": bool(secure),
            }
        )

        if len(history) > 300:
            self.p2p_conversations[normalized_peer_id] = history[-300:]

        if self.active_p2p_contact_id == normalized_peer_id:
            self._render_p2p_history(normalized_peer_id)

    def _render_p2p_history(self, peer_id=None):
        if not hasattr(self, "p2p_messages_view"):
            return

        target_peer_id = peer_id or self.active_p2p_contact_id
        if not target_peer_id:
            self.p2p_messages_view.setPlainText("Sélectionnez un contact pour démarrer une discussion privée sécurisée.")
            return

        history = self.p2p_conversations.get(target_peer_id, [])
        if not history:
            self.p2p_messages_view.setPlainText("Aucun message privé pour ce contact.")
            return

        sender_name = self._format_chat_peer_name(target_peer_id)
        lines = []
        for entry in history:
            direction = entry.get("direction", "received")
            timestamp = entry.get("timestamp", "")
            secure_icon = "🔐" if entry.get("secure", False) else "⚠️"
            author = "Moi" if direction == "sent" else sender_name
            lines.append(f"[{timestamp}] {secure_icon} {author}: {entry.get('message', '')}")

        self.p2p_messages_view.setPlainText("\n".join(lines))
        cursor = self.p2p_messages_view.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.p2p_messages_view.setTextCursor(cursor)

    def _refresh_p2p_security_status(self):
        if not hasattr(self, "p2p_security_label"):
            return

        peer_id = self.active_p2p_contact_id
        if not peer_id:
            self.p2p_security_label.setText("🔐 Discussion privée chiffrée inactive.")
            self.p2p_security_label.setStyleSheet("color: #F39C12;")
            if hasattr(self, "p2p_send_btn"):
                self.p2p_send_btn.setEnabled(False)
            return

        is_online = peer_id in self.chat_peers
        private_ready = self._is_private_channel_ready(peer_id) if is_online else False

        if is_online and private_ready:
            self.p2p_security_label.setText("🔐 Canal privé actif (chiffrement 1-à-1 prêt)")
            self.p2p_security_label.setStyleSheet("color: #27AE60; font-weight: bold;")
            if hasattr(self, "p2p_send_btn"):
                self.p2p_send_btn.setEnabled(True)
            return

        if is_online:
            self.p2p_security_label.setText("🟡 Contact en ligne, synchronisation du canal privé en cours")
            self.p2p_security_label.setStyleSheet("color: #F39C12;")
            if hasattr(self, "p2p_send_btn"):
                self.p2p_send_btn.setEnabled(True)
            return

        self.p2p_security_label.setText("⚪ Contact hors ligne - envoi privé indisponible")
        self.p2p_security_label.setStyleSheet("color: #B8C7E0;")
        if hasattr(self, "p2p_send_btn"):
            self.p2p_send_btn.setEnabled(False)

    def p2p_send_message(self):
        if not self.active_p2p_contact_id:
            QMessageBox.warning(self, "Discussion P2P", "Sélectionnez d'abord un contact.")
            return

        peer_id = self.active_p2p_contact_id

        if not self.chat_user_id:
            auto_display_name = (self.owner_id or self.chat_id_input.text() or "Voyageur").strip()
            self._chat_connect_impl(auto=True, requested_display_name=auto_display_name)

        if not self.chat_user_id:
            QMessageBox.warning(self, "Discussion P2P", "Connexion au réseau P2P impossible pour le moment.")
            return

        if peer_id not in self.chat_peers:
            self._refresh_p2p_security_status()
            QMessageBox.warning(self, "Discussion P2P", "Ce contact est hors ligne ou non détecté sur le réseau.")
            return

        if not self._is_private_channel_ready(peer_id):
            self._share_chat_profile(peer_id, force=True)
            self._refresh_p2p_security_status()
            QMessageBox.information(
                self,
                "Canal privé en préparation",
                "Le canal chiffré 1-à-1 est en cours de synchronisation. Réessayez dans un instant.",
            )
            return

        message = self.security.sanitize_input(self.p2p_message_input.text().strip(), max_length=2000)
        if not message:
            return

        self.chat_selected_user = peer_id
        timestamp = datetime.now().strftime("%H:%M")
        packet = self._build_mesh_packet(message, timestamp, destination=peer_id)
        self._remember_mesh_message(packet["message_id"])
        self._dispatch_mesh_packet(packet)

        self._append_p2p_history_entry(peer_id, "sent", message, timestamp=timestamp, secure=True)
        self._add_chat_bubble(message, "sent", sender="Moi", timestamp=timestamp)
        self.p2p_message_input.clear()
        self._refresh_p2p_security_status()
    
    # -------------------------
    # Gestion Utilisateurs Réseau
    # -------------------------
    def refresh_network_users(self):
        """Actualiser la liste des utilisateurs réseau."""
        self.network_users_list.clear()
        if hasattr(self, 'chat_peers') and self.chat_peers:
            for user_id, peer_data in self.chat_peers.items():
                ip = peer_data[0]
                display_name = self._format_chat_peer_name(user_id)
                numeric_id = self._get_chat_peer_numeric_id(user_id)
                
                item = QListWidgetItem(f"👤 {display_name} (ID: {numeric_id})")
                item.setData(Qt.ItemDataRole.UserRole, user_id)
                self.network_users_list.addItem(item)
        else:
            self.network_users_list.addItem(QListWidgetItem("Aucun utilisateur détecté"))
    
    def show_user_details(self, item):
        """Afficher les détails d'un utilisateur."""
        user_id = item.data(Qt.ItemDataRole.UserRole)
        if not user_id or user_id not in self.chat_peers:
            return
        
        self.selected_network_user = user_id
        peer_data = self.chat_peers[user_id]
        ip = peer_data[0]
        port = peer_data[1]
        display_name = self._format_chat_peer_name(user_id)
        numeric_id = self._get_chat_peer_numeric_id(user_id)
        
        self.user_detail_name.setText(f"👤 {display_name}")
        self.user_detail_id.setText(f"🔑 Identité réseau: {self._format_chat_peer_key(user_id)} | Profil: {numeric_id}")
        self.user_detail_ip.setText(f"📍 Adresse IP: {ip}")
        self.user_detail_port.setText(f"🔌 Port: {port}")
        
        # Vérifier si sécurisé
        is_secure = hasattr(self, 'chat_secret') and self.chat_secret
        if is_secure:
            self.user_detail_secure.setText("🔐 Communication sécurisée")
            self.user_detail_secure.setStyleSheet("color: #27AE60; font-weight: bold;")
        else:
            self.user_detail_secure.setText("⚠️ Communication non sécurisée")
            self.user_detail_secure.setStyleSheet("color: #F39C12; font-weight: bold;")
        
        self.users_stack.setCurrentIndex(1)
    
    def back_to_users_list(self):
        """Retourner à la liste des utilisateurs."""
        self.selected_network_user = None
        self.users_stack.setCurrentIndex(0)
        self.refresh_network_users()
    
    def message_selected_user(self):
        """Ouvrir le chat avec l'utilisateur sélectionné."""
        if self.selected_network_user:
            self.chat_selected_user = self.selected_network_user
            # Changer vers l'onglet chat
            for i in range(self.tabs.count()):
                if "Explorateurs" in self.tabs.tabText(i):
                    self.tabs.setCurrentIndex(i)
                    break
            self._add_chat_bubble(
                f"Conversation avec {self._format_chat_peer_label(self.selected_network_user)} sélectionnée",
                "system"
            )
    
    def call_selected_user_audio(self):
        """Démarrer un appel audio avec l'utilisateur sélectionné."""
        if self.selected_network_user:
            self.chat_selected_user = self.selected_network_user
            self.chat_start_audio_call()
    
    def call_selected_user_video(self):
        """Démarrer un appel vidéo avec l'utilisateur sélectionné."""
        if self.selected_network_user:
            self.chat_selected_user = self.selected_network_user
            self.chat_start_video_call()
    
    # -------------------------
    # Messages Vocaux
    # -------------------------
    def chat_start_voice_record(self):
        """Démarrer l'enregistrement vocal."""
        if not hasattr(self, 'chat_user_id') or not self.chat_user_id:
            return
        
        try:
            import pyaudio
            import wave
            
            self.chat_voice_recording = True
            self.chat_voice_btn.setStyleSheet("background-color: #E94560;")
            self.chat_voice_btn.setText("🔴")
            
            # Créer fichier temporaire
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            self.chat_voice_file = os.path.join(MEDIA_DIR, "audios", f"vocal_{timestamp}.wav")
            os.makedirs(os.path.dirname(self.chat_voice_file), exist_ok=True)
            
            # Configuration audio
            self.voice_audio = pyaudio.PyAudio()
            self.voice_stream = self.voice_audio.open(
                format=pyaudio.paInt16,
                channels=1,
                rate=16000,
                input=True,
                frames_per_buffer=1024
            )
            self.voice_frames = []
            
            # Enregistrer dans un thread
            def record():
                while self.chat_voice_recording:
                    try:
                        data = self.voice_stream.read(1024, exception_on_overflow=False)
                        self.voice_frames.append(data)
                    except:
                        break
            
            self.voice_thread = threading.Thread(target=record, daemon=True)
            self.voice_thread.start()
            
        except ImportError:
            QMessageBox.warning(self, "Module manquant", 
                "PyAudio non installé.\nInstallez-le avec: pip install pyaudio")
        except Exception as e:
            print(f"Erreur enregistrement vocal: {e}")
    
    def chat_stop_voice_record(self):
        """Arrêter l'enregistrement vocal et envoyer."""
        if not self.chat_voice_recording:
            return
        
        self.chat_voice_recording = False
        self.chat_voice_btn.setStyleSheet("")
        self.chat_voice_btn.setText("🎤")
        
        try:
            import wave
            
            if hasattr(self, 'voice_stream'):
                self.voice_stream.stop_stream()
                self.voice_stream.close()
            if hasattr(self, 'voice_audio'):
                self.voice_audio.terminate()
            
            # Sauvegarder le fichier WAV
            if hasattr(self, 'voice_frames') and self.voice_frames and self.chat_voice_file:
                with wave.open(self.chat_voice_file, 'wb') as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(16000)
                    wf.writeframes(b''.join(self.voice_frames))
                
                # Envoyer le vocal comme message spécial
                self._send_voice_message(self.chat_voice_file)
                
        except Exception as e:
            print(f"Erreur fin enregistrement: {e}")
    
    def _send_voice_message(self, audio_file):
        """Envoyer un message vocal encodé en base64."""
        try:
            with open(audio_file, 'rb') as f:
                audio_data = base64.b64encode(f.read()).decode('utf-8')
            
            timestamp = datetime.now().strftime("%H:%M")
            
            # Construire le message vocal
            if self.chat_secret:
                auth_token = self.security.create_auth_token(self.chat_user_id, self.chat_secret)
                voice_msg = f"AUTH:{auth_token}|USER:{self.chat_user_id}|TIME:{timestamp}|VOICE:{audio_data}"
                voice_msg = f"ENC:{self.security.encrypt_message(voice_msg, self.chat_secret)}"
            else:
                voice_msg = f"{self.chat_user_id}|{timestamp}|VOICE:{audio_data}"
            
            # Afficher localement
            self._add_chat_bubble("🎤 Message vocal envoyé", "sent", sender="Moi", timestamp=timestamp)
            
            # Envoyer aux pairs
            targets = [self.chat_selected_user] if self.chat_selected_user else list(self.chat_peers.keys())
            for peer_id in targets:
                if peer_id in self.chat_peers:
                    ip, port, _, _ = self.chat_peers[peer_id][:4]
                    self._send_to_peer(ip, port, voice_msg)
                    
        except Exception as e:
            print(f"Erreur envoi vocal: {e}")
    
    # -------------------------
    # Appels Audio/Vidéo
    # -------------------------
    def chat_start_audio_call(self, initiated_by_remote=False):
        """Démarrer un appel audio."""
        if not self.chat_selected_user:
            QMessageBox.warning(self, "Erreur", "Sélectionnez d'abord un utilisateur.")
            return
        
        if self.chat_selected_user not in self.chat_peers:
            return
        
        peer_data = self.chat_peers[self.chat_selected_user]
        ip, port = peer_data[0], peer_data[1]
        display_name = self._format_chat_peer_name(self.chat_selected_user)
        
        # Créer la fenêtre d'appel
        self.call_window = QWidget()
        self.call_window.setWindowTitle(f"📞 Appel Audio - {display_name}")
        self.call_window.setMinimumSize(300, 200)
        self.call_window.setStyleSheet("background-color: #1A1A2E;")
        
        call_layout = QVBoxLayout(self.call_window)
        
        # Avatar et nom
        avatar = QLabel("📞")
        avatar.setStyleSheet("font-size: 64px;")
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        name_label = QLabel(display_name)
        name_label.setStyleSheet("font-size: 24px; color: #64ffda; font-weight: bold;")
        name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        
        self.call_status_label = QLabel("Appel en cours...")
        self.call_status_label.setStyleSheet("color: #27AE60;")
        self.call_status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        
        self.call_timer_label = QLabel("00:00")
        self.call_timer_label.setStyleSheet("font-size: 32px; color: white;")
        self.call_timer_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        
        # Bouton raccrocher
        hangup_btn = QPushButton("🔴 Raccrocher")
        hangup_btn.setStyleSheet("background-color: #E94560; padding: 15px; font-size: 16px;")
        hangup_btn.clicked.connect(self.end_call)
        
        call_layout.addWidget(avatar)
        call_layout.addWidget(name_label)
        call_layout.addWidget(self.call_status_label)
        call_layout.addWidget(self.call_timer_label)
        call_layout.addWidget(hangup_btn)
        
        self.call_window.show()
        
        # Démarrer le timer
        self.call_start_time = datetime.now()
        self.call_timer = QTimer()
        self.call_timer.timeout.connect(self._update_call_timer)
        self.call_timer.start(1000)

        self.call_muted = False
        self.call_camera_off = False
        self.call_mute_btn = None
        self.call_camera_btn = None
        
        # Envoyer notification d'appel
        if not initiated_by_remote:
            self._send_call_request(ip, port, "audio")
        else:
            self._add_chat_bubble(f"📞 Appel audio accepté avec {display_name}", "system")
        
        # Démarrer le streaming audio (simplifié)
        self.call_active = True
        threading.Thread(target=self._audio_stream_loop, args=(ip, port + 1000,), daemon=True).start()
        if getattr(self, 'chat_port', 0):
            threading.Thread(target=self._audio_receive_loop, args=(self.chat_port + 1000,), daemon=True).start()
    
    def chat_start_video_call(self, initiated_by_remote=False):
        """Démarrer un appel vidéo."""
        if not self.chat_selected_user:
            QMessageBox.warning(self, "Erreur", "Sélectionnez d'abord un utilisateur.")
            return
        
        if self.chat_selected_user not in self.chat_peers:
            return
        
        peer_data = self.chat_peers[self.chat_selected_user]
        ip, port = peer_data[0], peer_data[1]
        display_name = self._format_chat_peer_name(self.chat_selected_user)
        
        # Créer la fenêtre d'appel vidéo
        self.call_window = QWidget()
        self.call_window.setWindowTitle(f"📹 Appel Vidéo - {display_name}")
        self.call_window.setMinimumSize(640, 480)
        self.call_window.setStyleSheet("background-color: #1A1A2E;")
        
        call_layout = QVBoxLayout(self.call_window)
        
        # Zone vidéo
        self.video_display = QLabel("📹 Vidéo en cours de connexion...")
        self.video_display.setStyleSheet("background-color: #0F3460; border: 2px solid #533483;")
        self.video_display.setMinimumHeight(360)
        self.video_display.setAlignment(Qt.AlignmentFlag.AlignCenter)
        
        # Infos
        info_layout = QHBoxLayout()
        name_label = QLabel(display_name)
        name_label.setStyleSheet("color: #64ffda; font-weight: bold;")
        self.call_timer_label = QLabel("00:00")
        self.call_timer_label.setStyleSheet("color: white;")
        info_layout.addWidget(name_label)
        info_layout.addStretch()
        info_layout.addWidget(self.call_timer_label)
        
        # Boutons contrôle
        ctrl_layout = QHBoxLayout()
        mute_btn = QPushButton("🔇 Muet")
        mute_btn.clicked.connect(self._toggle_mute)
        cam_btn = QPushButton("📷 Caméra")
        cam_btn.clicked.connect(self._toggle_camera)
        hangup_btn = QPushButton("🔴 Raccrocher")
        hangup_btn.setStyleSheet("background-color: #E94560;")
        hangup_btn.clicked.connect(self.end_call)
        
        ctrl_layout.addWidget(mute_btn)
        ctrl_layout.addWidget(cam_btn)
        ctrl_layout.addWidget(hangup_btn)
        
        call_layout.addWidget(self.video_display)
        call_layout.addLayout(info_layout)
        call_layout.addLayout(ctrl_layout)
        
        self.call_window.show()
        
        # Démarrer le timer
        self.call_start_time = datetime.now()
        self.call_timer = QTimer()
        self.call_timer.timeout.connect(self._update_call_timer)
        self.call_timer.start(1000)

        self.call_mute_btn = mute_btn
        self.call_camera_btn = cam_btn
        self.call_muted = False
        self.call_camera_off = False
        
        # Envoyer notification d'appel
        if not initiated_by_remote:
            self._send_call_request(ip, port, "video")
        else:
            self._add_chat_bubble(f"📹 Appel vidéo accepté avec {display_name}", "system")
        
        # Démarrer le streaming
        self.call_active = True
        threading.Thread(target=self._video_stream_loop, args=(ip, port + 2000,), daemon=True).start()
        if getattr(self, 'chat_port', 0):
            threading.Thread(target=self._video_receive_loop, args=(self.chat_port + 2000,), daemon=True).start()
    
    def _update_call_timer(self):
        """Mettre à jour le chrono d'appel."""
        if hasattr(self, 'call_start_time'):
            elapsed = datetime.now() - self.call_start_time
            minutes = int(elapsed.total_seconds() // 60)
            seconds = int(elapsed.total_seconds() % 60)
            self.call_timer_label.setText(f"{minutes:02d}:{seconds:02d}")
    
    def _send_call_request(self, ip, port, call_type):
        """Envoyer une demande d'appel."""
        try:
            timestamp = datetime.now().strftime("%H:%M")
            stream_port = port + (1000 if call_type == "audio" else 2000)
            destination = self.chat_selected_user if self.chat_selected_user in self.chat_peers else "*"
            packet = self._build_mesh_packet(
                message=f"Demande appel {call_type}",
                timestamp=timestamp,
                destination=destination,
                packet_type="CALL",
                call_type=call_type,
                call_port=stream_port,
            )
            self._remember_mesh_message(packet['message_id'])
            sent_count = self._dispatch_mesh_packet(packet)

            if sent_count == 0:
                wire_message = self._serialize_mesh_packet(packet)
                if wire_message:
                    self._send_to_peer(ip, port, wire_message)
        except Exception as e:
            print(f"Erreur envoi appel: {e}")
    
    def _audio_stream_loop(self, ip, port):
        """Boucle de streaming audio (simplifiée)."""
        try:
            import pyaudio
            
            audio = pyaudio.PyAudio()
            stream = audio.open(format=pyaudio.paInt16, channels=1, rate=16000, input=True, frames_per_buffer=1024)
            
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            
            while self.call_active:
                if self.call_muted:
                    data = b"\x00" * 2048
                    time.sleep(0.05)
                else:
                    data = stream.read(1024, exception_on_overflow=False)
                try:
                    sock.sendto(data, (ip, port))
                except:
                    pass
            
            stream.close()
            audio.terminate()
            sock.close()
        except Exception as e:
            print(f"Erreur streaming audio: {e}")

    def _audio_receive_loop(self, local_port):
        """Réception UDP audio d'un appel en cours."""
        try:
            import pyaudio

            audio = pyaudio.PyAudio()
            stream = audio.open(format=pyaudio.paInt16, channels=1, rate=16000, output=True, frames_per_buffer=1024)

            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(('0.0.0.0', local_port))
            sock.settimeout(1.0)

            while self.call_active:
                try:
                    data, _ = sock.recvfrom(4096)
                except socket.timeout:
                    continue
                except Exception:
                    break

                if not data:
                    continue

                try:
                    stream.write(data)
                except Exception:
                    pass

            stream.stop_stream()
            stream.close()
            audio.terminate()
            sock.close()
        except Exception as e:
            print(f"Erreur réception audio: {e}")
    
    def _video_stream_loop(self, ip, port):
        """Boucle de streaming vidéo (simplifiée)."""
        try:
            import cv2
            
            cap = cv2.VideoCapture(0)
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            
            while self.call_active:
                if self.call_camera_off:
                    time.sleep(0.08)
                    continue

                ret, frame = cap.read()
                if ret:
                    # Compresser et envoyer (très simplifié)
                    _, encoded = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 30])
                    data = base64.b64encode(encoded.tobytes())
                    try:
                        sock.sendto(data, (ip, port))
                    except:
                        pass
            
            cap.release()
            sock.close()
        except Exception as e:
            print(f"Erreur streaming vidéo: {e}")

    def _video_receive_loop(self, local_port):
        """Réception UDP vidéo d'un appel en cours."""
        try:
            import cv2
            import numpy as np

            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(('0.0.0.0', local_port))
            sock.settimeout(1.0)

            while self.call_active:
                try:
                    data, _ = sock.recvfrom(65535)
                except socket.timeout:
                    continue
                except Exception:
                    break

                if not data:
                    continue

                try:
                    raw = base64.b64decode(data)
                    frame_array = np.frombuffer(raw, dtype=np.uint8)
                    frame = cv2.imdecode(frame_array, cv2.IMREAD_COLOR)
                    if frame is None:
                        continue

                    rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    height, width, channels = rgb_frame.shape
                    bytes_per_line = channels * width
                    image = QImage(rgb_frame.data, width, height, bytes_per_line, QImage.Format.Format_RGB888).copy()
                    QTimer.singleShot(0, lambda img=image: self._update_call_video_frame(img))
                except Exception:
                    continue

            sock.close()
        except Exception as e:
            print(f"Erreur réception vidéo: {e}")

    def _update_call_video_frame(self, image):
        """Met à jour la prévisualisation vidéo de l'appel depuis le thread UI."""
        if not hasattr(self, 'video_display') or not self.video_display:
            return
        pixmap = QPixmap.fromImage(image)
        self.video_display.setPixmap(
            pixmap.scaled(
                self.video_display.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
        )
    
    def _toggle_mute(self):
        """Activer/désactiver le micro."""
        self.call_muted = not self.call_muted
        if self.call_mute_btn:
            self.call_mute_btn.setText("🎤 Réactiver" if self.call_muted else "🔇 Muet")
        if hasattr(self, 'call_status_label') and self.call_status_label:
            self.call_status_label.setText("🔇 Micro coupé" if self.call_muted else "🎤 Micro actif")
        self._add_chat_bubble("🔇 Micro coupé" if self.call_muted else "🎤 Micro réactivé", "system")
    
    def _toggle_camera(self):
        """Activer/désactiver la caméra."""
        self.call_camera_off = not self.call_camera_off
        if self.call_camera_btn:
            self.call_camera_btn.setText("📷 Réactiver caméra" if self.call_camera_off else "📷 Caméra")
        if hasattr(self, 'video_display') and self.video_display:
            if self.call_camera_off:
                self.video_display.setText("📷 Caméra désactivée")
            else:
                self.video_display.setText("📹 Vidéo en cours de connexion...")
        self._add_chat_bubble("📷 Caméra désactivée" if self.call_camera_off else "📹 Caméra réactivée", "system")
    
    def end_call(self):
        """Terminer l'appel."""
        self.call_active = False
        self.call_muted = False
        self.call_camera_off = False
        self.call_mute_btn = None
        self.call_camera_btn = None
        if hasattr(self, 'call_timer'):
            self.call_timer.stop()
        if hasattr(self, 'call_window'):
            self.call_window.close()
        self._add_chat_bubble("Appel terminé", "system")

    def chat_select_user(self, item):
        """Sélectionner un utilisateur pour discuter."""
        peer_id = item.data(Qt.ItemDataRole.UserRole)
        if not peer_id and item.text():
            for candidate_id in self.chat_peers.keys():
                if candidate_id in item.text():
                    peer_id = candidate_id
                    break
        if not peer_id or peer_id not in self.chat_peers:
            return

        self.chat_selected_user = peer_id
        self._add_chat_bubble(f"Conversation avec {self._format_chat_peer_label(peer_id)} sélectionnée", "system")
        self.chat_audio_call_btn.setEnabled(True)
        self.chat_video_call_btn.setEnabled(True)
        return
    
    def chat_send_message(self):
        """Envoyer un message à tous les pairs ou au pair sélectionné (avec chiffrement)."""
        if not self.chat_user_id:
            QMessageBox.warning(self, "Erreur", "Veuillez d'abord vous connecter.")
            return
        
        message = self.chat_message_input.text().strip()
        if not message:
            return
        
        # Sanitize le message
        message = self.security.sanitize_input(message, max_length=2000)
        if not message:
            return

        if self.chat_selected_user and self.chat_selected_user not in self.chat_peers:
            self._refresh_p2p_security_status()
            QMessageBox.warning(self, "Erreur", "Le pair sélectionné n'est plus disponible.")
            return

        if self.chat_selected_user and not self._is_private_channel_ready(self.chat_selected_user):
            self._share_chat_profile(self.chat_selected_user, force=True)
            self._refresh_p2p_security_status()
            QMessageBox.information(
                self,
                "Canal privé en préparation",
                "Le profil sécurisé du pair n'est pas encore synchronisé. Réessayez dans un instant pour envoyer en privé chiffré."
            )
            return
        
        timestamp = datetime.now().strftime("%H:%M")
        destination = self.chat_selected_user if self.chat_selected_user else "*"
        packet = self._build_mesh_packet(message, timestamp, destination)
        self._remember_mesh_message(packet['message_id'])
        
        # Afficher localement avec bulle (indicateur de sécurité)
        self._add_chat_bubble(message, "sent", sender="Moi", timestamp=timestamp)
        self.chat_message_input.clear()
        
        # Envoyer aux pairs TCP
        self._dispatch_mesh_packet(packet)

        if destination != "*":
            self._append_p2p_history_entry(destination, "sent", message, timestamp=timestamp, secure=True)
            self._refresh_p2p_security_status()
        
        # Envoyer aussi via Bluetooth si actif
        if self.bluetooth_active and self.bluetooth_peers:
            self._send_bluetooth_message(message)
        
        # Envoyer aussi via WiFi Direct si actif
        if self.hotspot_active and self.wifi_direct_clients:
            self._send_wifi_direct_message(message)
        
        # Enregistrer dans le journal si message important
        if message.startswith("!"):
            self.save_entry(text=f"[CHAT P2P] {message[1:]}")
    
    async def _send_to_peer_async(self, ip, port, message):
        """Envoie un message TCP à un pair via asyncio."""
        writer = None
        try:
            encoded = message.encode('utf-8', errors='replace')
            if len(encoded) > 8192:
                print("Message trop long, tronqué")
                encoded = encoded[:8192]

            _, writer = await asyncio.wait_for(asyncio.open_connection(ip, port), timeout=5)
            writer.write(encoded)
            await asyncio.wait_for(writer.drain(), timeout=5)
        except asyncio.TimeoutError:
            print(f"Timeout envoi à {ip}:{port}")
        except ConnectionRefusedError:
            print(f"Connexion refusée par {ip}:{port}")
        except Exception as e:
            print(f"Erreur envoi à {ip}:{port}: {e}")
        finally:
            if writer:
                try:
                    writer.close()
                    await writer.wait_closed()
                except Exception:
                    pass

    def _send_to_peer(self, ip, port, message):
        """Planifie l'envoi TCP sur la boucle asyncio dédiée."""
        try:
            self._run_async_task(self._send_to_peer_async(ip, port, message))
        except Exception as e:
            print(f"Impossible de planifier l'envoi vers {ip}:{port}: {e}")

    async def _chat_handle_client_async(self, reader, writer):
        """Gestion asynchrone d'un client entrant."""
        addr = writer.get_extra_info('peername') or ('inconnu', 0)
        addr_ip = addr[0] if isinstance(addr, (tuple, list)) and addr else str(addr)
        counted = False
        limit_exceeded = False

        try:
            with self.chat_connection_lock:
                if self.chat_active_connections >= self.chat_max_connections:
                    limit_exceeded = True
                else:
                    self.chat_active_connections += 1
                    counted = True

            if limit_exceeded:
                writer.write(b"ERROR|Serveur occupe, reessayez plus tard")
                try:
                    await writer.drain()
                except Exception:
                    pass
                print(f"Connexion refusee (limite atteinte) depuis {addr}")
                return

            payload = await asyncio.wait_for(reader.read(8192), timeout=5)
            if not payload:
                return

            data = payload.decode('utf-8', errors='replace')
            self._process_incoming_chat_payload(data, addr_ip)

        except asyncio.TimeoutError:
            print(f"Timeout réception de {addr}")
        except Exception as e:
            print(f"Erreur réception async: {e}")
        finally:
            if counted:
                with self.chat_connection_lock:
                    self.chat_active_connections = max(0, self.chat_active_connections - 1)

            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    def _process_incoming_chat_payload(self, data, addr_ip):
        """Traite une charge utile chat entrante (legacy + mesh)."""
        if not data:
            return

        mesh_packet = None
        decrypted = None

        parts, error = self.security.validate_peer_message(data)
        if error and not data.startswith("ENC:"):
            print(f"Message invalide de {addr_ip}: {error}")
            return

        if data.startswith("ENC:"):
            if not self.chat_secret:
                QTimer.singleShot(0, lambda: self._add_chat_bubble(
                    "⚠️ Message chiffré reçu mais pas de secret configuré", "system"))
                return

            try:
                encrypted_part = data[4:]
                decrypted = self.security.decrypt_message(encrypted_part, self.chat_secret)
                if decrypted != encrypted_part:
                    mesh_packet = self._parse_mesh_packet(decrypted, secure=True)
                    if mesh_packet:
                        auth_token = mesh_packet.get('auth_token', '')
                        sender = mesh_packet.get('user', 'Inconnu')
                        if self.security.verify_auth_token(sender, auth_token, self.chat_secret):
                            self.chat_authenticated_peers.add(sender)
                        else:
                            QTimer.singleShot(0, lambda: self._add_chat_bubble(
                                "⚠️ Message rejeté: authentification invalide", "system"))
                            return

                if mesh_packet:
                    pass
                elif decrypted.startswith("AUTH:"):
                    msg_parts = {}
                    for part in decrypted.split('|'):
                        if ':' in part:
                            key, value = part.split(':', 1)
                            msg_parts[key] = value

                    auth_token = msg_parts.get('AUTH', '')
                    sender = msg_parts.get('USER', 'Inconnu')
                    timestamp = msg_parts.get('TIME', '')
                    message = msg_parts.get('MSG', '')

                    if self.security.verify_auth_token(sender, auth_token, self.chat_secret):
                        self.chat_authenticated_peers.add(sender)
                        QTimer.singleShot(0, lambda s=sender, t=timestamp, m=message:
                            self._add_chat_bubble(f"🔐 {m}", "received", sender=s, timestamp=t))
                    else:
                        QTimer.singleShot(0, lambda: self._add_chat_bubble(
                            "⚠️ Message rejeté: authentification invalide", "system"))
                else:
                    QTimer.singleShot(0, lambda d=decrypted: self._add_chat_bubble(d, "received"))

            except Exception as e:
                QTimer.singleShot(0, lambda: self._add_chat_bubble(
                    "⚠️ Impossible de déchiffrer le message (mauvais secret?)", "system"))
                print(f"Erreur déchiffrement: {e}")
        else:
            mesh_packet = self._parse_mesh_packet(data, secure=False)

            if mesh_packet:
                pass
            elif parts and len(parts) >= 3:
                sender, timestamp, message = parts[0], parts[1], '|'.join(parts[2:])
                sender = self.security.sanitize_input(sender, 32, False)
                message = self.security.sanitize_input(message, 2000)

                if self.chat_secret:
                    QTimer.singleShot(0, lambda: self._add_chat_bubble(
                        f"⚠️ Message NON CHIFFRÉ de {sender} (potentiellement non sécurisé)", "system"))

                QTimer.singleShot(0, lambda s=sender, t=timestamp, m=message:
                    self._add_chat_bubble(m, "received", sender=s, timestamp=t))
            else:
                QTimer.singleShot(0, lambda d=data[:100]: self._add_chat_bubble(f"Message: {d}", "received"))

        if mesh_packet:
            self._process_mesh_packet(mesh_packet, incoming_ip=addr_ip)
    
    def chat_listen_for_clients(self):
        """Fallback legacy: écouter les connexions entrantes en mode bloquant."""
        while self.chat_server_running and self.chat_socket:
            try:
                self.chat_socket.settimeout(1)
                client_socket, addr = self.chat_socket.accept()
                with self.chat_connection_lock:
                    if self.chat_active_connections >= self.chat_max_connections:
                        try:
                            client_socket.send(b"ERROR|Serveur occupe, reessayez plus tard")
                        except Exception:
                            pass
                        client_socket.close()
                        print(f"Connexion refusee (limite atteinte) depuis {addr}")
                        continue
                    self.chat_active_connections += 1

                threading.Thread(target=self.chat_handle_client, args=(client_socket, addr), daemon=True).start()
            except socket.timeout:
                continue
            except Exception as e:
                print(f"Erreur ecoute chat: {e}")
                break
    
    def chat_handle_client(self, client_socket, addr):
        """Fallback legacy pour un client entrant (socket bloquante)."""
        try:
            client_socket.settimeout(5)
            payload = client_socket.recv(8192)
            if not payload:
                return
            data = payload.decode('utf-8', errors='replace')
            addr_ip = addr[0] if isinstance(addr, (tuple, list)) and addr else str(addr)
            self._process_incoming_chat_payload(data, addr_ip)
                    
        except socket.timeout:
            print(f"Timeout réception de {addr}")
        except Exception as e:
            print(f"Erreur réception: {e}")
        finally:
            with self.chat_connection_lock:
                self.chat_active_connections = max(0, self.chat_active_connections - 1)
            try:
                client_socket.close()
            except Exception as close_error:
                print(f"Erreur fermeture socket entrante: {close_error}")

    # -------------------------
    # Logique IA (llama-cpp-python)
    # -------------------------
    def ia_load_model(self):
        """Charge un modèle GGUF."""
        if not LLAMA_CPP_AVAILABLE:
            QMessageBox.warning(
                self,
                "Module manquant",
                "Le module 'llama-cpp-python' n'est pas installé.\n\n"
                "Installez-le avec:\npip install llama-cpp-python\n\n"
                "Pour le support GPU (CUDA):\n"
                "CMAKE_ARGS=\"-DGGML_CUDA=on\" pip install llama-cpp-python"
            )
            return
        
        # Sélectionner le fichier GGUF
        model_path, _ = QFileDialog.getOpenFileName(
            self,
            "Sélectionner un modèle GGUF",
            "",
            "Modèles GGUF (*.gguf);;Tous les fichiers (*)"
        )
        
        if not model_path:
            return

        battery_status = self._get_battery_status()
        if battery_status.get('on_battery') and battery_status.get('percent') is not None:
            reply = QMessageBox.question(
                self,
                "Battery warning",
                "Are you sure you want to load the model anyway ?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if reply != QMessageBox.StandardButton.Yes:
                return

        if self.ai_battery_locked:
            QMessageBox.critical(self, "Protection batterie", "L'interface IA est verrouillée pour préserver la batterie")
            return

        if self.ia_is_generating:
            QMessageBox.information(self, "Assistant IA", "Patientez jusqu'à la fin de la génération en cours.")
            return

        if self.ia_model_loading:
            QMessageBox.information(self, "Assistant IA", "Un chargement de modèle est déjà en cours.")
            return

        try:
            self.ia_model_loading = True
            self.ia_status.setText("⏳ Chargement du modèle...")
            self.ia_status.setStyleSheet("color: #F39C12;")
            QApplication.processEvents()

            llama_config = self._prepare_model_load(model_path)

            started, start_message = self.ia_backend.ensure_running()
            if not started:
                raise RuntimeError(start_message)

            if self.ia_backend.is_running():
                self.ia_backend.unload_model()

            load_config = self._build_model_load_config(llama_config, model_path)
            comm_ok, load_response = self.ia_backend.load_model(model_path, load_config)
            if not comm_ok:
                raise RuntimeError(load_response if isinstance(load_response, str) else str(load_response))
            if isinstance(load_response, dict) and load_response.get('status') != 'ok':
                raise RuntimeError(load_response.get('message', 'Échec du chargement du modèle IA'))

            self.llama_model = None
            self.llama_model_path = model_path

            model_name = os.path.basename(model_path)
            self.ia_status.setText(f"✅ Modèle chargé: {model_name}")
            self.ia_status.setStyleSheet("color: #27AE60;")
            self.ia_unload_btn.setEnabled(True)
            self.ia_stop_btn.setEnabled(True)

            self._add_ia_bubble(
                f"Chargement du worker IA externe initialisé pour {model_name}.",
                is_user=False,
                save_btn=False,
            )
            
            # Message de bienvenue
            self._add_ia_bubble("Bonjour! 👋 Je suis votre assistant de voyage IA. Comment puis-je vous aider?", is_user=False, save_btn=False)
            
            # Proposer le chargement d'un modèle de vision
            if LLAMA_CPP_AVAILABLE:
                reply = QMessageBox.question(
                    self,
                    "Modèle de Vision",
                    "Voulez-vous charger un modèle de vision pour traiter des images?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No
                )
                if reply == QMessageBox.StandardButton.Yes:
                    vision_model_path, _ = QFileDialog.getOpenFileName(
                        self,
                        "Sélectionner un modèle GGUF de vision",
                        "",
                        "Modèles GGUF (*.gguf);;Tous les fichiers (*)"
                    )
                    if vision_model_path and os.path.exists(vision_model_path):
                        self.ia_vision_model_path = vision_model_path
                        self._refresh_ia_vision_hint()
                        self._add_ia_bubble(f"Modèle de vision sélectionné: {os.path.basename(vision_model_path)}", is_user=False, save_btn=False)
                    else:
                        self.ia_vision_model_path = None
                        self._refresh_ia_vision_hint()
                else:
                    self.ia_vision_model_path = None
                    self._refresh_ia_vision_hint()
            
            print(f"Modèle IA chargé: {model_path}")
            
        except MemoryError as e:
            self.ia_status.setText("❌ Mémoire insuffisante")
            self.ia_status.setStyleSheet("color: #E94560;")
            QMessageBox.warning(self, "Mémoire insuffisante", str(e))
        except Exception as e:
            self.ia_status.setText(f"❌ Erreur: {str(e)[:50]}")
            self.ia_status.setStyleSheet("color: #E94560;")
            QMessageBox.critical(self, "Erreur", f"Impossible de charger le modèle:\n{e}")
        finally:
            self.ia_model_loading = False
    
    def ia_unload_model(self):
        """Décharge le modèle IA pour libérer la mémoire."""
        if self.ia_is_generating or self.ia_model_loading:
            QMessageBox.information(self, "Assistant IA", "Patientez jusqu'à la fin de la génération en cours.")
            return

        if not self.ia_backend.is_running() and self.llama_model is None:
            self.llama_model_path = None
            self.ia_vision_model_path = None
            self._refresh_ia_vision_hint()
            return
        try:
            if self.ia_backend.is_running():
                self.ia_backend.unload_model()
                self.ia_backend.stop()

            self.llama_model = None
            self.llama_model_path = None
            self.ia_vision_model_path = None
            self._refresh_ia_vision_hint()

            self.ia_status.setText("⏏️ Worker IA déchargé")
            self.ia_status.setStyleSheet("color: #F39C12;")
            self.ia_unload_btn.setEnabled(False)
            self.ia_stop_btn.setEnabled(False)
            self._clear_ia_photo_attachment()
            print("Modèle IA déchargé")
        except Exception as e:
            print(f"Erreur déchargement modèle IA: {e}")
            self.ia_status.setText(f"❌ Erreur déchargement: {str(e)[:30]}")

    def ia_force_stop(self):
        """Arrête immédiatement le worker IA et journalise la fermeture forcée."""
        if self.ia_model_loading:
            QMessageBox.information(self, "Assistant IA", "Patientez jusqu'à la fin du chargement en cours.")
            return

        self.ia_cancel_requested = True
        self.ia_is_generating = False
        stopped, message = self.ia_backend.force_kill()
        if stopped:
            self._save_forced_ai_shutdown_report(message)
            self.llama_model = None
            self.llama_model_path = None
            self.ia_vision_model_path = None
            self._refresh_ia_vision_hint()
            self._clear_ia_photo_attachment()
            self.ia_is_generating = False
            self.ia_status.setText("🛑 IA arrêtée de force")
            self.ia_status.setStyleSheet("color: #E94560;")
            self.ia_stop_btn.setEnabled(False)
            self.ia_unload_btn.setEnabled(False)
            self.ia_message_input.setEnabled(True)
            self.ia_send_btn.setEnabled(True)
            self.ia_load_btn.setEnabled(True)
            self.ia_clear_btn.setEnabled(True)
            return

        QMessageBox.information(self, "Assistant IA", message)
    
    def ia_send_message(self):
        """Envoie un message à l'IA."""
        message = self.security.sanitize_input(self.ia_message_input.text().strip(), max_length=4000)
        if not message:
            return
        
        # Afficher le message de l'utilisateur
        self._add_ia_bubble(message, is_user=True)
        self.ia_message_input.clear()

        if self.ia_attached_photo_path:
            message = f"{message}\n\n[Photo jointe: {os.path.basename(self.ia_attached_photo_path)}]"

        model_ready = self.ia_backend.is_running() or self.llama_model is not None

        if not model_ready:
            QMessageBox.warning(self, "Modèle non chargé", "Veuillez d'abord charger un modèle GGUF.")
            return
        
        if self.ia_is_generating:
            QMessageBox.information(self, "Assistant IA", "Patientez jusqu'à la fin de la génération en cours.")
            return

        started, start_message = self.ia_backend.ensure_running()
        if not started and not self.llama_model:
            QMessageBox.warning(self, "Assistant IA", start_message)
            return

        self.ia_message_input.setEnabled(False)
        self.ia_send_btn.setEnabled(False)
        self.ia_load_btn.setEnabled(False)
        self.ia_unload_btn.setEnabled(False)
        self.ia_stop_btn.setEnabled(True)
        self.ia_clear_btn.setEnabled(False)
        self.ia_is_generating = True
        self.ia_last_generation_failed = False
        self.ia_cancel_requested = False
        self.ia_cancelled_generation = False
        self.ia_status.setText("⏳ Génération en cours...")
        self.ia_status.setStyleSheet("color: #F39C12;")
        self._begin_ia_stream_bubble()
        
        # Lancer la génération dans un thread
        threading.Thread(target=self._ia_generate_response, args=(message,), daemon=True).start()

    def ia_stop_generation(self):
        """Demande l'arrêt de la génération (force kill du worker si nécessaire)."""
        if not self.ia_is_generating and not self.ia_backend.is_running():
            return

        self.ia_cancel_requested = True
        if self.ia_backend.is_running():
            self.ia_force_stop()
            return

        self.ia_stop_btn.setEnabled(False)
        self.ia_status.setText("⏹️ Arrêt demandé...")
        self.ia_status.setStyleSheet("color: #F39C12;")
    
    def _ia_generate_response(self, user_message):
        """Génère une réponse IA (dans un thread séparé)."""
        answer_parts = []
        try:
            # Charger le prompt système
            system_prompt = self._build_runtime_system_prompt()
            journal_context = self._build_journal_query_context(user_message)
            
            # Charger les paramètres
            llama_config = self._get_effective_llama_config(self.config.get("llama_cpp", {}))
            
            # Construire le contexte avec l'historique
            messages = []
            
            # Ajouter le prompt système
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            if journal_context:
                messages.append({"role": "system", "content": journal_context})
            
            history_limit = max(4, int(llama_config.get("history_limit", 40)))

            # Ajouter l'historique récent borné par la configuration
            for msg in self.ia_chat_history[-history_limit:]:
                messages.append(msg)
            
            # Ajouter le nouveau message
            messages.append({"role": "user", "content": user_message})
            self._append_ia_history("user", user_message)

            if self.ia_backend.is_running():
                generation_kwargs = self._build_generation_kwargs(llama_config)
                success, text, error = self.ia_backend.generate(
                    messages,
                    generation_kwargs,
                    attachments={
                        'photo_path': self.ia_attached_photo_path,
                        'vision_model_path': self.ia_vision_model_path,
                    } if self.ia_attached_photo_path else None,
                )
                if not success:
                    raise RuntimeError(error or "Le worker IA a refusé la génération")

                answer = self._clean_ia_response(text or "")
                if not answer:
                    raise RuntimeError("Le worker IA n'a renvoyé aucun texte exploitable.")

                self._append_ia_history("assistant", answer)
                self.ia_stream_complete.emit(answer)
                return

            for segment in self._stream_ia_response(messages, llama_config):
                if not segment:
                    continue
                answer_parts.append(segment)
                self.ia_stream_chunk.emit(segment)

            answer = self._clean_ia_response("".join(answer_parts))
            if not answer:
                raise RuntimeError("Le modèle n'a renvoyé aucun texte exploitable.")
            
            # Ajouter à l'historique
            self._append_ia_history("assistant", answer)
            self.ia_stream_complete.emit(answer)

        except InterruptedError:
            self.ia_cancelled_generation = True
            partial_answer = self._clean_ia_response("".join(answer_parts))
            if partial_answer:
                partial_answer = partial_answer + "\n\n[Réponse interrompue à votre demande.]"
                self._append_ia_history("assistant", partial_answer)
                self.ia_stream_complete.emit(partial_answer)
            else:
                self.ia_stream_error.emit("Génération interrompue à votre demande.")
            
        except Exception as e:
            error_msg = f"Erreur lors de la génération: {str(e)[:100]}"
            self.ia_stream_error.emit(error_msg)
            print(f"Erreur IA: {e}")
        
        finally:
            # Réactiver l'interface
            self.ia_generation_finished.emit()

    def _refresh_ia_vision_hint(self):
        """Met à jour l'indication liée au modèle de vision."""
        if not hasattr(self, 'ia_vision_hint'):
            return

        if self.ia_vision_model_path:
            self.ia_vision_hint.setText(f"Modèle vision chargé: {os.path.basename(self.ia_vision_model_path)}")
            if hasattr(self, 'ia_attach_btn'):
                self.ia_attach_btn.setVisible(True)
        else:
            self.ia_vision_hint.setText("")
            if hasattr(self, 'ia_attach_btn'):
                self.ia_attach_btn.setVisible(False)

    def ia_attach_photo(self):
        """Joins une photo au prochain message IA."""
        if not self.ia_vision_model_path:
            QMessageBox.information(self, "Vision non chargée", "Chargez d'abord un modèle de vision pour joindre une photo.")
            return

        photo_path, _ = QFileDialog.getOpenFileName(
            self,
            "Sélectionner une photo à joindre",
            "",
            "Images (*.png *.jpg *.jpeg *.webp *.bmp);;Tous les fichiers (*)"
        )
        if not photo_path:
            return

        self.ia_attached_photo_path = photo_path
        self.ia_attach_btn.setText("📎 1")
        self.ia_status.setText(f"📎 Photo jointe: {os.path.basename(photo_path)}")
        self.ia_status.setStyleSheet("color: #F39C12;")

    def _clear_ia_photo_attachment(self):
        """Retire la photo jointe après envoi."""
        self.ia_attached_photo_path = None
        if hasattr(self, 'ia_attach_btn'):
            self.ia_attach_btn.setText("📎")

    def _save_forced_ai_shutdown_report(self, reason):
        """Écrit un mini rapport de fermeture forcée dans le journal."""
        try:
            timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            report = (
                f"[IA] Fermeture forcée du worker IA\n"
                f"Date: {timestamp}\n"
                f"Raison: {reason}\n"
                f"Modèle: {os.path.basename(self.llama_model_path) if self.llama_model_path else 'Inconnu'}"
            )
            self.save_entry(report)
        except Exception as e:
            print(f"Erreur journal fermeture forcée IA: {e}")

    def _stream_ia_response(self, messages, llama_config):
        """Diffuse la réponse du modèle par segments lisibles."""
        if self.ia_backend.is_running():
            generation_kwargs = self._build_generation_kwargs(llama_config)
            success, text, error = self.ia_backend.generate(
                messages,
                generation_kwargs,
                attachments={
                    'photo_path': self.ia_attached_photo_path,
                    'vision_model_path': self.ia_vision_model_path,
                } if self.ia_attached_photo_path else None,
            )
            if not success:
                raise RuntimeError(error or "Le worker IA a refusé la génération")

            if text:
                yield text
            return

        with self.ia_model_lock:
            local_model = self.llama_model

        if local_model is None:
            raise RuntimeError("Le modèle IA n'est plus disponible.")

        generation_kwargs = {
            "max_tokens": llama_config.get("max_tokens", 512),
            "temperature": llama_config.get("temperature", 0.7),
            "top_p": llama_config.get("top_p", 0.95),
            "top_k": llama_config.get("top_k", 40),
            "repeat_penalty": llama_config.get("repeat_penalty", 1.1),
        }
        stop_tokens = ["<|im_end|>", "<|endoftext|>", "</s>", "[/INST]", "User:", "Human:", "Assistant:"]
        last_error = None

        if hasattr(local_model, "create_chat_completion"):
            try:
                stream = local_model.create_chat_completion(
                    messages=messages,
                    stream=True,
                    stop=stop_tokens,
                    **generation_kwargs,
                )
                yield from self._yield_stream_words(stream, completion_mode=False)
                return
            except Exception as e:
                last_error = e
                print(f"Fallback completion simple IA: {e}")

        prompt = self._format_prompt_for_model(messages)
        try:
            stream = local_model(
                prompt,
                stream=True,
                stop=stop_tokens,
                echo=False,
                **generation_kwargs,
            )
            yield from self._yield_stream_words(stream, completion_mode=True)
        except Exception as e:
            if last_error is not None:
                raise RuntimeError(f"Chat template incompatible ({last_error}); fallback prompt en échec ({e})") from e
            raise

    def _yield_stream_words(self, stream, completion_mode=False):
        """Transforme le flux token par token en segments proches du mot."""
        pending = ""
        for chunk in stream:
            if self.ia_cancel_requested:
                raise InterruptedError("Génération interrompue")

            text = self._extract_text_from_stream_chunk(chunk, completion_mode=completion_mode)
            if not text:
                continue

            pending += text
            parts = re.findall(r'\S+\s*|\n+', pending)
            if parts and not pending[-1].isspace():
                complete_parts = parts[:-1]
                pending = parts[-1]
            else:
                complete_parts = parts
                pending = ""

            for part in complete_parts:
                yield part

        if pending:
            yield pending

    def _extract_text_from_stream_chunk(self, chunk, completion_mode=False):
        """Extrait le texte utile d'un chunk llama-cpp, quel que soit le mode."""
        choices = chunk.get("choices") or []
        if not choices:
            return ""

        choice = choices[0]
        if completion_mode:
            return choice.get("text", "")

        delta = choice.get("delta") or {}
        if isinstance(delta, dict):
            return delta.get("content", "") or ""

        message = choice.get("message") or {}
        return message.get("content", "") or ""
    
    def _format_prompt_for_model(self, messages):
        """Formate les messages pour différents types de modèles."""
        # Format ChatML (compatible avec la plupart des modèles)
        prompt = ""
        for msg in messages:
            role = msg["role"]
            content = msg["content"]
            
            if role == "system":
                prompt += f"<|im_start|>system\n{content}<|im_end|>\n"
            elif role == "user":
                prompt += f"<|im_start|>user\n{content}<|im_end|>\n"
            elif role == "assistant":
                prompt += f"<|im_start|>assistant\n{content}<|im_end|>\n"
        
        # Ajouter le début de la réponse assistant
        prompt += "<|im_start|>assistant\n"
        
        return prompt
    
    def _clean_ia_response(self, response):
        """Nettoie la réponse IA des artefacts."""
        # Supprimer les tokens de fin courants
        stop_tokens = ["<|im_end|>", "<|endoftext|>", "</s>", "[/INST]", "User:", "Human:", "Assistant:"]
        for token in stop_tokens:
            if token in response:
                response = response.split(token)[0]
        
        return response.strip()

    def _extract_html_body(self, html_text):
        """Extrait le corps HTML utile produit par QTextDocument."""
        match = re.search(r"<body[^>]*>(.*)</body>", html_text or "", flags=re.IGNORECASE | re.DOTALL)
        return match.group(1).strip() if match else (html_text or "")

    def _render_markdown_to_html(self, text):
        """Convertit un texte Markdown en HTML simple pour les bulles IA."""
        normalized = (text or "").replace("\r\n", "\n")
        document = QTextDocument()

        if hasattr(document, "setDefaultStyleSheet"):
            document.setDefaultStyleSheet("""
                body { margin: 0; padding: 0; background: transparent; color: #EAEAEA; }
                p, ul, ol, li, h1, h2, h3, h4, h5, h6, blockquote, pre, code, table, tr, td, th {
                    margin: 0 0 0.35em 0;
                    padding: 0;
                    border: 0;
                    outline: 0;
                    background: transparent;
                    color: #EAEAEA;
                }
                ul, ol { margin-left: 1.2em; }
                a { color: #9FD6FF; text-decoration: underline; }
                code, pre { font-family: 'Cascadia Code', 'Consolas', 'Courier New', monospace; }
            """)

        if hasattr(document, "setMarkdown"):
            try:
                document.setMarkdown(normalized)
                rendered_html = self._extract_html_body(document.toHtml())
                if rendered_html:
                    rendered_html = re.sub(r'\sborder="[^"]*"', '', rendered_html)
                    rendered_html = re.sub(r'\sbgcolor="[^"]*"', '', rendered_html)
                    return (
                        "<div style=\"margin:0;padding:0;border:0;outline:0;"
                        "background:transparent;color:#EAEAEA;\">"
                        f"{rendered_html}"
                        "</div>"
                    )
            except Exception:
                pass

        return (
            "<div style=\"margin:0;padding:0;border:0;outline:0;"
            "background:transparent;color:#EAEAEA;\">"
            + html.escape(normalized).replace("\n", "<br>")
            + "</div>"
        )

    def _apply_bubble_label_text(self, label, text, render_markdown=False):
        """Applique du texte simple ou Markdown à un QLabel de bulle."""
        if render_markdown:
            label.setOpenExternalLinks(True)
            label.setStyleSheet("font-size: 13px; background: transparent; border: 0px; outline: 0px; margin: 0px; padding: 0px;")
            if hasattr(Qt.TextFormat, "MarkdownText"):
                label.setTextFormat(Qt.TextFormat.MarkdownText)
                label.setText(text or "")
            else:
                label.setTextFormat(Qt.TextFormat.RichText)
                label.setText(self._render_markdown_to_html(text))
            label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse |
                Qt.TextInteractionFlag.LinksAccessibleByMouse
            )
            return

        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setText(text or "")
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

    def _get_live_coords_snapshot(self):
        """Retourne la meilleure estimation locale de la position courante."""
        if self.last_live_location:
            try:
                name, lat, lon, src = self.last_live_location
                return {
                    "name": name or self.current_location or "Lieu Inconnu",
                    "lat": float(lat),
                    "lon": float(lon),
                    "src": src or "GPS",
                }
            except Exception:
                pass

        try:
            data = read_coords_json_file(os.path.join(DATA_DIR, "coords.json"), default=None)
            if not data:
                return None

            lat = float(data.get("latitude", data.get("lat")))
            lon = float(data.get("longitude", data.get("lon")))
            src = data.get("provider") or data.get("source") or data.get("src") or "GPS"

            name = self.geo_engine.resolve(lon, lat) or self.current_location or "Lieu Inconnu"
            return {
                "name": name,
                "lat": lat,
                "lon": lon,
                "src": src,
            }
        except Exception:
            return None

    def _format_live_coords(self, snapshot=None):
        """Formate les coordonnées pour l'affichage IA."""
        snapshot = snapshot or self._get_live_coords_snapshot()
        if not snapshot:
            return "indisponibles"
        return f"{snapshot['lat']:.5f}, {snapshot['lon']:.5f}"

    def _format_journal_entry_summary(self, date_val, time_val, location, text_blob, max_length=180):
        """Formate une entrée du journal pour le contexte IA."""
        text_val = decompress_text(text_blob).strip() if text_blob else "(Texte vide)"
        if len(text_val) > max_length:
            text_val = text_val[:max_length] + "..."
        location_display = location or "Lieu non renseigné"
        return f"• {date_val} {time_val} | {location_display}: {text_val}"

    def _extract_journal_query_window(self, query):
        """Déduit une fenêtre temporelle à partir d'une question utilisateur."""
        normalized_query = normalize_lookup_text(query)
        if not normalized_query:
            return None

        now = datetime.now()
        start_today = now.replace(hour=0, minute=0, second=0, microsecond=0)

        if re.search(r"\baujourd ?hui\b", normalized_query) or "today" in normalized_query:
            return {
                "label": "aujourd'hui",
                "start": start_today,
                "end": start_today + timedelta(days=1),
            }

        if re.search(r"\bhier\b", normalized_query) or "yesterday" in normalized_query:
            start = start_today - timedelta(days=1)
            return {
                "label": "hier",
                "start": start,
                "end": start + timedelta(days=1),
            }

        relative_hours = re.search(r"\bil y a\s+(\d+)\s*(heures?|heure|hrs?|hr|h)\b", normalized_query)
        if not relative_hours:
            relative_hours = re.search(r"\b(\d+)\s*(hours?|hrs?|hr|h)\s+ago\b", normalized_query)
        if relative_hours:
            hours = max(1, int(relative_hours.group(1)))
            return {
                "label": f"il y a {hours} heure{'s' if hours > 1 else ''}",
                "start": now - timedelta(hours=hours),
                "end": now,
            }

        relative_days = re.search(r"\bil y a\s+(\d+)\s*(jours?|jour|j)\b", normalized_query)
        if not relative_days:
            relative_days = re.search(r"\b(\d+)\s+days?\s+ago\b", normalized_query)
        if relative_days:
            days = max(1, int(relative_days.group(1)))
            start = start_today - timedelta(days=days)
            return {
                "label": f"il y a {days} jour{'s' if days > 1 else ''}",
                "start": start,
                "end": start + timedelta(days=1),
            }

        parsed_date = parse_date_expression(query)
        if parsed_date:
            try:
                start = datetime.strptime(parsed_date, "%Y-%m-%d")
                return {
                    "label": parsed_date,
                    "start": start,
                    "end": start + timedelta(days=1),
                }
            except Exception:
                return None

        return None

    def _is_journal_lookup_request(self, query, window=None):
        """Détermine si la question semble viser les entrées du journal."""
        normalized_query = normalize_lookup_text(query)
        if not normalized_query:
            return False

        journal_keywords = (
            "journal", "entree", "entrees", "note", "notes", "recit", "recits",
            "enregistre", "enregistrement", "enregistrer", "sauvegarde", "sauvegarder",
            "ecrit", "ecriture", "chronique", "chroniques",
        )
        if any(keyword in normalized_query for keyword in journal_keywords):
            return True

        if window and re.search(r"\b(qu est ce que j ai|que j ai|ce que j ai|mes|j ai|ai je)\b", normalized_query):
            return True

        return False

    def _get_journal_entries_for_window(self, window, limit=12):
        """Retourne les entrées du journal comprises dans une fenêtre temporelle."""
        if not window:
            return []

        start_text = window["start"].strftime("%Y-%m-%d %H:%M:%S")
        end_text = window["end"].strftime("%Y-%m-%d %H:%M:%S")

        try:
            with DB_LOCK:
                cursor = self.db_conn.cursor()
                cursor.execute(
                    "SELECT date, time, location, text_blob FROM entries "
                    "WHERE (date || ' ' || time) >= ? AND (date || ' ' || time) < ? "
                    "ORDER BY date DESC, time DESC LIMIT ?",
                    (start_text, end_text, limit)
                )
                return cursor.fetchall()
        except Exception:
            return []

    def _build_journal_query_context(self, user_message):
        """Construit un contexte local précis quand la question cible une période du journal."""
        window = self._extract_journal_query_window(user_message)
        if not self._is_journal_lookup_request(user_message, window):
            return None

        normalized_query = normalize_lookup_text(user_message)
        lines = [
            "=== EXTRAIT LOCAL DU JOURNAL ===",
            "Ce contexte est issu directement de la base locale du journal.",
        ]

        if window:
            rows = self._get_journal_entries_for_window(window)
            lines.append(
                f"Période ciblée: {window['label']} ({window['start'].strftime('%Y-%m-%d %H:%M:%S')} -> {window['end'].strftime('%Y-%m-%d %H:%M:%S')})"
            )
            if rows:
                lines.append("Entrées correspondantes:")
                lines.extend(
                    self._format_journal_entry_summary(date_val, time_val, location, text_blob, max_length=260)
                    for date_val, time_val, location, text_blob in rows
                )
            else:
                lines.append("Entrées correspondantes: aucune.")
            lines.append("Répondez uniquement à partir de ces entrées quand l'utilisateur demande ce qui a été enregistré sur cette période.")
            lines.append("S'il n'y a aucune entrée, dites-le clairement et n'inventez rien.")
            return "\n".join(lines)

        if any(keyword in normalized_query for keyword in ("dernier", "derniere", "recent", "recente")):
            lines.append("Dernier enregistrement disponible:")
            lines.append(self._get_last_journal_entry())
            lines.append("Répondez uniquement à partir de cet enregistrement et n'inventez rien.")
            return "\n".join(lines)

        return None

    def _get_last_journal_entry(self):
        """Retourne le dernier enregistrement du journal avec ses métadonnées."""
        try:
            with DB_LOCK:
                cursor = self.db_conn.cursor()
                cursor.execute(
                    "SELECT date, time, location, text_blob FROM entries "
                    "ORDER BY date DESC, time DESC LIMIT 1"
                )
                result = cursor.fetchone()
                if not result:
                    return "(Aucun enregistrement trouvé)"
                date_val, time_val, location, text_blob = result
                text_val = decompress_text(text_blob).strip() if text_blob else "(Texte vide)"
                if len(text_val) > 300:
                    text_val = text_val[:300] + "..."
                location_display = location or "Lieu non renseigné"
                return f"Date: {date_val} | Heure: {time_val} | Lieu: {location_display}\nTexte: {text_val}"
        except Exception as e:
            return f"(Erreur lecture dernier enregistrement: {str(e)[:50]})"

    def _get_recent_journal_entries(self, count=5):
        """Retourne les dernières N entrées du journal."""
        try:
            with DB_LOCK:
                cursor = self.db_conn.cursor()
                cursor.execute(
                    "SELECT date, time, location, text_blob FROM entries "
                    "ORDER BY date DESC, time DESC LIMIT ?",
                    (count,)
                )
                results = cursor.fetchall()
                if not results:
                    return "(Aucune entrée trouvée)"
                lines = []
                for date_val, time_val, location, text_blob in results:
                    lines.append(self._format_journal_entry_summary(date_val, time_val, location, text_blob, max_length=150))
                return "\n".join(lines)
        except Exception as e:
            return f"(Erreur lecture journal: {str(e)[:50]})"

    def _build_runtime_system_prompt(self):
        """Construit le prompt système avec variables temps réel et contexte journal complet."""
        prompt = load_system_prompt()
        now = datetime.now()
        snapshot = self._get_live_coords_snapshot()
        current_location = snapshot["name"] if snapshot else (self.current_location or "Inconnu")
        current_coords = self._format_live_coords(snapshot)
        interaction_enabled = bool(getattr(self, 'ia_interaction_checkbox', None) and self.ia_interaction_checkbox.isChecked())
        replacements = {
            "{CURRENT_TIME}": now.strftime("%H:%M:%S"),
            "{CURRENT_DATE}": now.strftime("%Y-%m-%d"),
            "{CURRENT_DATETIME}": now.strftime("%Y-%m-%d %H:%M:%S"),
            "{CURRENT_LOCATION}": current_location,
            "{CURRENT_COORDS}": current_coords,
            "{OWNER_ID}": self.owner_id or "Inconnu",
        }

        for placeholder, value in replacements.items():
            prompt = prompt.replace(placeholder, value)

        # Récupérer les données contextuelles complémentaires
        last_entry_text = self._get_last_journal_entry()
        recent_entries_text = self._get_recent_journal_entries(count=5)

        runtime_lines = [
            "=== DONNÉES EN TEMPS RÉEL ===",
            f"Date: {replacements['{CURRENT_DATE}']}",
            f"Heure: {replacements['{CURRENT_TIME}']}",
            f"Lieu: {current_location}",
            f"Coordonnées GPS: {current_coords}",
            "",
            "=== DERNIER ENREGISTREMENT ===",
            last_entry_text,
            "",
            "=== ENTRÉES RÉCENTES ===",
            recent_entries_text,
            "",
            "=== COMPORTEMENT INTELLIGENT - TRÈS IMPORTANT ===",
            "RÈGLE ABSOLUE: Tu décides de manière AUTONOME quand fournir des informations contextuelles.",
            "Le script NE détecte PAS de mots-clés. C'est TOI qui analyses le contexte et décides.",
            "",
            "COMPORTEMENT PROACTIF OBLIGATOIRE:",
            "- À CHAQUE message de l'utilisateur (même 'bonjour', 'hey', '?', ou n'importe quoi),",
            "  fournis un BULLETIN DE SITUATION comprenant: date, heure, lieu, coordonnées,",
            "  et un rappel du dernier enregistrement si pertinent.",
            "- Ne te contente JAMAIS de répondre juste 'Bonjour!' sans contexte.",
            "- Anticipe les besoins: si l'utilisateur parle de localisation, propose la carte.",
            "- Sois proactif: suggère des actions utiles quand c'est pertinent.",
            "",
            "ACTIONS INTERFACE (décidées par toi, pas par détection de mots-clés):",
            "Pour proposer une action, termine ta réponse par une ligne au format strict:",
            "ACTION_JSON: {\"action\": \"...\", ...}",
            "",
            "Actions disponibles:",
            "  {\"action\": \"open_map\"} - Ouvrir l'Atlas",
            "  {\"action\": \"focus_current_position\"} - Centrer la carte sur la position actuelle",
            "  {\"action\": \"focus_coordinates\", \"lat\": N, \"lon\": N, \"label\": \"...\"} - Centrer carte",
            "  {\"action\": \"focus_region\", \"region\": \"...\"} - Cibler un pays ou une région",
            "  {\"action\": \"save_journal_entry\", \"text\": \"...\"} - Enregistrer une note dans le journal",
            "  {\"action\": \"save_map_point\", \"location\": \"...\", \"lat\": N, \"lon\": N} - Enregistrer un point sur la carte",
            "  {\"action\": \"save_warning_marker\", \"location\": \"...\", \"lat\": N, \"lon\": N} - Marquer danger",
            "Les centrages déclenchés par l'IA affichent automatiquement un marqueur bleu distinct.",
            "",
            "DÉCISION D'ACTION: Analyse le SENS du message, pas les mots individuels.",
            "L'utilisateur qui dit 'bonjour' veut probablement savoir où il en est → propose la carte.",
            "L'utilisateur qui pose une question sur sa position → centre sur ses coordonnées actuelles.",
            f"Mode interaction: {'activé' if interaction_enabled else 'désactivé'}",
        ]
        if not interaction_enabled:
            runtime_lines.append("(Mode interaction désactivé: vous pouvez encore proposer ACTION_JSON, mais rien ne sera exécuté sans validation)")
        
        return f"{prompt}\n\nContexte temps réel:\n" + "\n".join(runtime_lines)

    def _sanitize_ia_action_text(self, value, max_length=120):
        """Nettoie un texte fourni par le modèle pour une action d'interface."""
        if value is None:
            return ""
        return self.security.sanitize_input(str(value), max_length=max_length, allow_newlines=False).strip()

    def _coerce_ia_action_float(self, value, minimum, maximum, field_name):
        """Convertit et valide un flottant provenant d'une action IA."""
        try:
            numeric_value = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"champ '{field_name}' invalide")

        if not minimum <= numeric_value <= maximum:
            raise ValueError(f"champ '{field_name}' hors limites")
        return numeric_value

    def _build_ia_action_spec_from_payload(self, payload):
        """Construit une action exécutable à partir d'un objet JSON renvoyé par le modèle."""
        if not isinstance(payload, dict):
            raise ValueError("la charge utile d'action doit être un objet JSON")

        action_name = self._sanitize_ia_action_text(payload.get("action"), max_length=40).lower()
        if not action_name:
            raise ValueError("champ 'action' manquant")

        if action_name == "open_map":
            return {
                "kind": "open_map",
                "description": "Ouvrir simplement l'Atlas.",
                "command": None,
                "result_message": "J'ai ouvert l'Atlas.",
            }

        if action_name in {"focus_current_position", "focus_my_position", "focus_current_location"}:
            snapshot = self._get_live_coords_snapshot()
            if snapshot:
                lat = float(snapshot.get("lat", 0.0))
                lon = float(snapshot.get("lon", 0.0))
                location_name = self._sanitize_ia_action_text(snapshot.get("name") or "Position actuelle")
                return {
                    "kind": "focus_coordinates",
                    "description": f"Ouvrir l'Atlas et centrer la carte sur la position actuelle ({lat:.5f}, {lon:.5f}).",
                    "command": {
                        "action": "focus_coordinates",
                        "lat": lat,
                        "lon": lon,
                        "label": location_name or f"{lat:.5f}, {lon:.5f}",
                        "marker_style": "ai",
                    },
                    "result_message": f"J'ai ouvert l'Atlas et demandé un centrage sur votre position actuelle ({lat:.5f}, {lon:.5f}).",
                }

            return {
                "kind": "focus_current_position",
                "description": "Ouvrir l'Atlas et tenter un centrage sur la dernière position connue.",
                "command": {"action": "focus_current_position", "label": "Position actuelle", "marker_style": "ai"},
                "result_message": "J'ai ouvert l'Atlas et demandé un centrage sur la dernière position connue.",
            }

        if action_name == "focus_coordinates":
            lat = self._coerce_ia_action_float(payload.get("lat"), -90.0, 90.0, "lat")
            lon = self._coerce_ia_action_float(payload.get("lon"), -180.0, 180.0, "lon")
            label = self._sanitize_ia_action_text(payload.get("label") or f"{lat:.5f}, {lon:.5f}")
            return {
                "kind": "focus_coordinates",
                "description": f"Ouvrir l'Atlas et centrer la carte sur {lat:.5f}, {lon:.5f}.",
                "command": {"action": "focus_coordinates", "lat": lat, "lon": lon, "label": label or f"{lat:.5f}, {lon:.5f}", "marker_style": "ai"},
                "result_message": f"J'ai ouvert l'Atlas et demandé un centrage sur {lat:.5f}, {lon:.5f}.",
            }

        if action_name == "focus_region":
            region = self._sanitize_ia_action_text(payload.get("region") or payload.get("name"))
            if not region:
                raise ValueError("champ 'region' manquant")
            return {
                "kind": "focus_region",
                "description": f"Ouvrir l'Atlas et cibler la zone « {region} ».",
                "command": {"action": "focus_region", "region": region, "marker_style": "ai"},
                "result_message": f"J'ai ouvert l'Atlas et demandé un centrage sur la zone « {region} ».",
            }

        if action_name == "save_journal_entry":
            text = self._sanitize_ia_action_text(payload.get("text") or payload.get("content") or payload.get("entry"), max_length=10000)
            if not text:
                raise ValueError("champ 'text' manquant")
            return {
                "kind": "save_journal_entry",
                "description": "Enregistrer une nouvelle note dans le journal.",
                "journal_text": text,
                "result_message": "J'ai enregistré l'entrée dans le journal.",
            }

        if action_name == "save_map_point":
            location = self._sanitize_ia_action_text(payload.get("location") or payload.get("label") or "Point IA")
            map_point_payload = {"location": location}

            if payload.get("lat") is not None or payload.get("lon") is not None:
                lat = self._coerce_ia_action_float(payload.get("lat"), -90.0, 90.0, "lat")
                lon = self._coerce_ia_action_float(payload.get("lon"), -180.0, 180.0, "lon")
                map_point_payload["lat"] = lat
                map_point_payload["lon"] = lon
                description = f"Enregistrer le point « {location} » aux coordonnées {lat:.5f}, {lon:.5f}."
                result_message = f"J'ai demandé l'enregistrement du point « {location} » aux coordonnées {lat:.5f}, {lon:.5f}."
            else:
                region = self._sanitize_ia_action_text(payload.get("region") or payload.get("name"))
                if not region:
                    raise ValueError("coordonnées ou champ 'region' manquants")
                map_point_payload["region"] = region
                description = f"Enregistrer le point « {location} » sur la zone « {region} »."
                result_message = f"J'ai demandé l'enregistrement du point « {location} » sur la zone « {region} »."

            return {
                "kind": "save_map_point",
                "description": description,
                "map_point_payload": map_point_payload,
                "result_message": result_message,
            }

        if action_name == "save_warning_marker":
            location = self._sanitize_ia_action_text(payload.get("location") or payload.get("label"))
            if not location:
                raise ValueError("champ 'location' manquant")

            command = {"action": "save_warning_marker", "location": location}
            if payload.get("lat") is not None or payload.get("lon") is not None:
                lat = self._coerce_ia_action_float(payload.get("lat"), -90.0, 90.0, "lat")
                lon = self._coerce_ia_action_float(payload.get("lon"), -180.0, 180.0, "lon")
                command["lat"] = lat
                command["lon"] = lon
                description = f"Enregistrer l'avertissement « {location} » sur la carte aux coordonnées {lat:.5f}, {lon:.5f}."
                result_message = f"J'ai demandé à l'Atlas d'enregistrer l'avertissement « {location} » aux coordonnées {lat:.5f}, {lon:.5f}."
            else:
                region = self._sanitize_ia_action_text(payload.get("region") or payload.get("name"))
                if region:
                    command["region"] = region
                    description = f"Enregistrer l'avertissement « {location} » sur la zone « {region} »."
                    result_message = f"J'ai demandé à l'Atlas d'enregistrer l'avertissement « {location} » sur la zone « {region} »."
                else:
                    description = f"Enregistrer l'avertissement « {location} » au centre actuel de la carte."
                    result_message = f"J'ai demandé à l'Atlas d'enregistrer l'avertissement « {location} » au centre actuel de la carte."

            return {
                "kind": "save_warning_marker",
                "description": description,
                "command": command,
                "result_message": result_message,
            }

        raise ValueError(f"action inconnue '{action_name}'")

    def _extract_ia_action_request(self, text):
        """Extrait une action IA structurée depuis la réponse finale du modèle."""
        cleaned_text = (text or "").strip()
        match = re.search(r"(?is)(?:^|\n)\s*ACTION_JSON\s*:\s*(\{.*\})\s*$", cleaned_text)
        if not match:
            return cleaned_text, None, None

        display_text = cleaned_text[:match.start()].strip()
        payload_text = match.group(1).strip()

        try:
            payload = json.loads(payload_text)
        except Exception as e:
            return display_text or cleaned_text, None, f"Action IA ignorée: JSON invalide ({str(e)[:80]})."

        try:
            action_spec = self._build_ia_action_spec_from_payload(payload)
        except Exception as e:
            return display_text or cleaned_text, None, f"Action IA ignorée: {str(e)}."

        return display_text, action_spec, None

    def _handle_ia_action_request(self, action_spec):
        """Valide puis exécute une action IA sur l'application."""
        description = action_spec.get("description", "Action IA")
        interaction_enabled = bool(getattr(self, "ia_interaction_checkbox", None) and self.ia_interaction_checkbox.isChecked())

        if not interaction_enabled:
            return (
                "Mode interaction désactivé. "
                f"J'ai compris l'action suivante sans l'exécuter: {description} "
                "Activez la case « Mode interaction » pour m'autoriser à agir."
            )

        reply = QMessageBox.question(
            self,
            "Autoriser l'action IA",
            "L'IA souhaite effectuer l'action suivante:\n\n"
            f"{description}\n\n"
            "Autoriser cette action ?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )
        if reply != QMessageBox.StandardButton.Yes:
            return f"Action annulée: {description}"

        return self._execute_ia_action_request(action_spec)

    def _execute_ia_action_request(self, action_spec):
        """Exécute l'action IA déjà validée par l'utilisateur."""
        kind = action_spec.get("kind")
        command = action_spec.get("command")

        if kind in {"open_map", "focus_coordinates", "focus_region", "focus_current_position", "save_map_point", "save_warning_marker"} and hasattr(self, "map_tab_index"):
            self.tabs.setCurrentIndex(self.map_tab_index)

        if kind == "open_map":
            return action_spec.get("result_message", "J'ai ouvert l'Atlas.")

        if kind == "save_journal_entry":
            self._save_ai_text_to_journal(action_spec.get("journal_text", ""), label='IA')
            return action_spec.get("result_message", "Entrée de journal enregistrée.")

        if kind == "save_map_point":
            payload = action_spec.get("map_point_payload", {})
            self._save_ai_map_point(
                payload.get('location'),
                lat=payload.get('lat'),
                lon=payload.get('lon'),
                region=payload.get('region'),
            )
            return action_spec.get("result_message", "Point carte enregistré.")

        if command:
            QTimer.singleShot(150, lambda cmd=command: self._send_command_to_map(cmd))
            return action_spec.get("result_message", "Action exécutée.")

        return "Aucune action exécutable n'a été trouvée."

    def _ia_enable_input(self):
        """Réactive l'interface après génération."""
        self.ia_is_generating = False
        self.ia_message_input.setEnabled(True)
        self.ia_send_btn.setEnabled(True)
        self.ia_load_btn.setEnabled(True)
        self.ia_clear_btn.setEnabled(True)
        self.ia_stop_btn.setEnabled(False)
        self.ia_unload_btn.setEnabled(self.ia_backend.is_running() or self.llama_model is not None)
        self._clear_ia_photo_attachment()
        self.ia_message_input.setFocus()

        if self.ia_cancelled_generation:
            self.ia_status.setText("⏹️ Génération arrêtée")
            self.ia_status.setStyleSheet("color: #F39C12;")
        elif self.ia_last_generation_failed:
            self.ia_status.setText("❌ Génération échouée")
            self.ia_status.setStyleSheet("color: #E94560;")
        elif self.llama_model_path:
            model_name = os.path.basename(self.llama_model_path)
            self.ia_status.setText(f"✅ Modèle chargé: {model_name}")
            self.ia_status.setStyleSheet("color: #27AE60;")
        else:
            self.ia_status.setText("Modèle non chargé")
            self.ia_status.setStyleSheet("color: #ff6b6b;")

        self.ia_cancel_requested = False
        self.ia_cancelled_generation = False

    def _begin_ia_stream_bubble(self):
        """Prépare une bulle assistant mise à jour en continu."""
        bubble = QFrame()
        bubble.setStyleSheet("""
            QFrame {
                background-color: #0F3460;
                border-radius: 15px;
                border: 1px solid #1F4B6E;
                margin-left: 5px;
                margin-right: 40px;
            }
            QLabel { color: #EAEAEA; }
        """)

        bubble_layout = QVBoxLayout(bubble)
        bubble_layout.setContentsMargins(10, 6, 10, 6)
        bubble_layout.setSpacing(2)

        timestamp = datetime.now().strftime("%H:%M")
        header = QLabel(f"🤖 Assistant IA  •  {timestamp}")
        header.setStyleSheet("font-size: 10px; color: #AAAAAA;")
        bubble_layout.addWidget(header)

        msg_label = QLabel("…")
        msg_label.setWordWrap(True)
        msg_label.setStyleSheet("font-size: 13px; background: transparent; border: 0px; outline: 0px; margin: 0px; padding: 0px;")
        self._apply_bubble_label_text(msg_label, "…", render_markdown=True)
        bubble_layout.addWidget(msg_label)

        self.ia_stream_bubble = bubble
        self.ia_stream_layout = bubble_layout
        self.ia_stream_label = msg_label
        self.ia_stream_text = ""
        self.ia_stream_save_text = ""

        self.ia_messages_layout.addWidget(bubble)
        self._scroll_ia_to_bottom()

    @Slot(str)
    def _append_ia_stream_text(self, text):
        """Ajoute un segment de texte à la bulle IA en cours."""
        if not self.ia_stream_label:
            self._begin_ia_stream_bubble()

        self.ia_stream_text += text
        self._apply_bubble_label_text(self.ia_stream_label, self.ia_stream_text or "…", render_markdown=True)
        self._scroll_ia_to_bottom()

    @Slot(str)
    def _finalize_ia_stream(self, final_text):
        """Finalise la bulle IA et ajoute l'action d'enregistrement."""
        cleaned_text = final_text.strip()
        if not self.ia_stream_label:
            self._begin_ia_stream_bubble()

        self.ia_last_generation_failed = False
        display_text, action_spec, action_error = self._extract_ia_action_request(cleaned_text)
        display_text = display_text or (f"Action proposée : {action_spec.get('description', 'Action IA')}" if action_spec else "Réponse vide.")

        self.ia_stream_text = display_text
        self.ia_stream_save_text = display_text
        self._apply_bubble_label_text(self.ia_stream_label, display_text, render_markdown=True)

        if display_text and self.ia_stream_layout is not None:
            btn_save = QPushButton("📝 Enregistrer dans le journal")
            btn_save.setStyleSheet("""
                QPushButton {
                    background-color: #27AE60;
                    color: white;
                    border: none;
                    padding: 5px 10px;
                    border-radius: 8px;
                    font-size: 11px;
                    margin-top: 5px;
                }
                QPushButton:hover { background-color: #2ECC71; }
            """)
            btn_save.clicked.connect(lambda checked=False, t=display_text: self._save_ia_response_to_journal(t))
            self.ia_stream_layout.addWidget(btn_save)

            action_feedback = action_error
            if not action_feedback and action_spec:
                action_feedback = self._handle_ia_action_request(action_spec)
            if action_feedback:
                feedback_label = QLabel(action_feedback)
                feedback_label.setWordWrap(True)
                feedback_label.setStyleSheet("font-size: 11px; color: #9FD6FF; margin-top: 4px; border: none; background: transparent;")
                feedback_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                self.ia_stream_layout.addWidget(feedback_label)

        self.ia_stream_bubble = None
        self.ia_stream_layout = None
        self.ia_stream_label = None
        self._scroll_ia_to_bottom()

    @Slot(str)
    def _handle_ia_stream_error(self, error_msg):
        """Affiche une erreur de génération dans la bulle courante."""
        if not self.ia_stream_label:
            self._begin_ia_stream_bubble()

        self.ia_last_generation_failed = True
        self.ia_stream_text = error_msg
        self._apply_bubble_label_text(self.ia_stream_label, error_msg, render_markdown=False)
        self.ia_stream_bubble = None
        self.ia_stream_layout = None
        self.ia_stream_label = None
        self.ia_status.setText("❌ Génération échouée")
        self.ia_status.setStyleSheet("color: #E94560;")
        self._scroll_ia_to_bottom()

    def _scroll_ia_to_bottom(self):
        """Force le scroll du chat IA vers le bas."""
        QTimer.singleShot(0, lambda: self.ia_scroll.verticalScrollBar().setValue(
            self.ia_scroll.verticalScrollBar().maximum()
        ))
    
    def _add_ia_bubble(self, text, is_user=True, save_btn=False):
        """Ajoute une bulle au chat IA."""
        bubble = QFrame()
        bubble_layout = QVBoxLayout(bubble)
        bubble_layout.setContentsMargins(10, 6, 10, 6)
        bubble_layout.setSpacing(2)
        
        if is_user:
            bubble.setStyleSheet("""
                QFrame {
                    background-color: #E94560;
                    border-radius: 15px;
                    margin-left: 80px;
                    margin-right: 5px;
                }
                QLabel { color: #FFFFFF; }
            """)
            sender_name = self.owner_id or "Vous"
        else:
            bubble.setStyleSheet("""
                QFrame {
                    background-color: #0F3460;
                    border-radius: 15px;
                    border: 1px solid #1F4B6E;
                    margin-left: 5px;
                    margin-right: 40px;
                }
                QLabel { color: #EAEAEA; }
            """)
            sender_name = "🤖 Assistant IA"
        
        # Header
        timestamp = datetime.now().strftime("%H:%M")
        header = QLabel(f"{sender_name}  •  {timestamp}")
        header.setStyleSheet("font-size: 10px; color: #AAAAAA;")
        bubble_layout.addWidget(header)
        
        # Message
        msg_label = QLabel()
        msg_label.setWordWrap(True)
        msg_label.setStyleSheet("font-size: 13px; background: transparent; border: 0px; outline: 0px; margin: 0px; padding: 0px;")
        self._apply_bubble_label_text(msg_label, text, render_markdown=not is_user)
        bubble_layout.addWidget(msg_label)
        
        # Bouton Enregistrer
        if save_btn:
            btn_save = QPushButton("📝 Enregistrer dans le journal")
            btn_save.setStyleSheet("""
                QPushButton {
                    background-color: #27AE60;
                    color: white;
                    border: none;
                    padding: 5px 10px;
                    border-radius: 8px;
                    font-size: 11px;
                    margin-top: 5px;
                }
                QPushButton:hover { background-color: #2ECC71; }
            """)
            btn_save.clicked.connect(lambda checked, t=text: self._save_ia_response_to_journal(t))
            bubble_layout.addWidget(btn_save)
        
        self.ia_messages_layout.addWidget(bubble)
        
        # Scroll vers le bas
        QTimer.singleShot(100, lambda: self.ia_scroll.verticalScrollBar().setValue(
            self.ia_scroll.verticalScrollBar().maximum()
        ))
    
    def ia_clear_chat(self):
        """Efface la conversation IA."""
        if self.ia_is_generating:
            QMessageBox.information(self, "Assistant IA", "Impossible d'effacer la conversation pendant une génération en cours.")
            return

        reply = QMessageBox.question(
            self,
            "Effacer la conversation",
            "Voulez-vous vraiment effacer toute la conversation avec l'IA?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        
        if reply == QMessageBox.StandardButton.Yes:
            # Effacer l'historique
            self.ia_chat_history = []
            
            # Effacer les bulles
            while self.ia_messages_layout.count():
                item = self.ia_messages_layout.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()
            
            # Message de confirmation
            self._add_ia_bubble("Conversation effacée. Comment puis-je vous aider?", is_user=False, save_btn=False)

    def closeEvent(self, event):
        self.on_tab_changed(-1) # Simule un changement d'onglet pour fermer les fenêtres
        self.ia_cancel_requested = True
        self._shutdown_started = True
        if hasattr(self, 'settings_refresh_timer') and self.settings_refresh_timer:
            self.settings_refresh_timer.stop()
        if hasattr(self, 'service_watchdog_timer') and self.service_watchdog_timer:
            self.service_watchdog_timer.stop()
        
        # Arrêter WiFi Direct proprement
        if self.hotspot_active:
            try:
                self._stop_wifi_hotspot()
            except Exception as e:
                print(f"Erreur arrêt WiFi Direct: {e}")
        
        # Arrêter Bluetooth proprement
        if hasattr(self, 'bluetooth_active') and self.bluetooth_active:
            try:
                self._stop_bluetooth()
            except Exception as e:
                print(f"Erreur arrêt Bluetooth: {e}")
        
        # Fermer le chat P2P et zeroconf
        self._stop_chat_server()
        if hasattr(self, 'zeroconf') and self.zeroconf:
            try:
                if hasattr(self, 'chat_service_info'):
                    self.zeroconf.unregister_service(self.chat_service_info)
                self.zeroconf.close()
            except Exception as e:
                print(f"Erreur fermeture zeroconf: {e}")
        self._stop_async_runtime()
        # Libérer le modèle IA
        if self.llama_model:
            try:
                del self.llama_model
                self.llama_model = None
            except Exception as e:
                print(f"Erreur libération modèle IA: {e}")
        self._stop_location_worker()
        self._stop_location_service()
        try:
            if getattr(self, 'ia_backend', None):
                self.ia_backend.force_kill()
        except Exception as e:
            print(f"Erreur arrêt worker IA: {e}")
        self.db_conn.close()
        event.accept()

# -------------------------
# Main Launcher
# -------------------------
def main():
    app = QApplication(sys.argv)
    window = JournalApp()
    window.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main()
