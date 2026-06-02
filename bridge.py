"""
TBCHardcore Bridge — bridge.py
Version joueur — aucun secret Discord.
Lit les SavedVariables WoW et envoie les événements au relais central.
"""

# ================================================================
#  PRÉ-CONFIGURATION (remplie automatiquement par make_dist.bat)
#  Ne pas modifier manuellement.
# ================================================================
RELAY_URL = ""   # ex: https://tbchc-relay.railway.app
RELAY_KEY = ""   # clé secrète partagée
# ================================================================

import os
import re
import time
import json
import uuid
import base64
import hashlib
import logging
import getpass
import sys
from pathlib import Path

import requests
import psutil
from cryptography.fernet import Fernet

# Répertoire du script (stable quel que soit le répertoire de lancement)
if getattr(sys, 'frozen', False):
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent

# ----------------------------------------------------------------
#  Logging
# ----------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(BASE_DIR / "bridge.log", encoding="utf-8"),
        logging.StreamHandler(),
    ]
)
log = logging.getLogger("HCBridge")

# ----------------------------------------------------------------
#  Chiffrement local (lié à la machine)
# ----------------------------------------------------------------
def _machine_key() -> bytes:
    digest = hashlib.sha256(str(uuid.getnode()).encode()).digest()
    return base64.urlsafe_b64encode(digest)

def encrypt(v: str) -> str:
    return Fernet(_machine_key()).encrypt(v.encode()).decode()

def decrypt(v: str) -> str:
    return Fernet(_machine_key()).decrypt(v.encode()).decode()

# ----------------------------------------------------------------
#  Config chiffrée
# ----------------------------------------------------------------
CONFIG_FILE = BASE_DIR / "config.enc"

def config_exists() -> bool:
    return Path(CONFIG_FILE).exists()

def save_config(data: dict):
    with open(CONFIG_FILE, "w") as f:
        json.dump({k: encrypt(v) for k, v in data.items()}, f, indent=2)
    log.info("Config sauvegardée.")

def load_config() -> dict:
    with open(CONFIG_FILE) as f:
        enc = json.load(f)
    return {k: decrypt(v) for k, v in enc.items()}

# ----------------------------------------------------------------
#  Détection automatique SavedVariables
# ----------------------------------------------------------------
def find_saved_variables() -> list:
    import glob
    found = []
    for base in [
        r"C:\World of Warcraft\_anniversary_",
        r"C:\Program Files\World of Warcraft\_anniversary_",
        r"C:\Program Files (x86)\World of Warcraft\_anniversary_",
        r"D:\World of Warcraft\_anniversary_",
        r"E:\World of Warcraft\_anniversary_",
        r"C:\Program Files (x86)\World of Warcraft\_classic_tbc",
        r"C:\Program Files (x86)\World of Warcraft\_classic_era",
        r"C:\World of Warcraft",
        r"C:\Program Files\World of Warcraft",
        r"C:\Program Files (x86)\World of Warcraft",
        r"D:\World of Warcraft",
        r"E:\World of Warcraft",
    ]:
        pattern = os.path.join(base, "WTF", "Account", "*",
                               "SavedVariables", "TBCHardcore.lua")
        found.extend(glob.glob(pattern))
    return found

# ----------------------------------------------------------------
#  Setup interactif
# ----------------------------------------------------------------
def setup():
    print("\n" + "="*52)
    print("  TBCHardcore Bridge — Configuration")
    print("="*52 + "\n")

    print("Recherche automatique de WoW...")
    matches = find_saved_variables()
    sv_path = None
    if len(matches) == 1:
        sv_path = matches[0]
        print(f"  Trouvé : {sv_path}")
    elif len(matches) > 1:
        print("  Plusieurs comptes détectés :")
        for i, m in enumerate(matches):
            print(f"  [{i+1}] {m}")
        try:    sv_path = matches[int(input("  Choisir (numéro) : ").strip()) - 1]
        except: sv_path = matches[0]
    else:
        sv_path = input("  WoW non trouvé. Chemin SavedVariables : ").strip()

    if RELAY_URL and RELAY_KEY:
        relay_url = RELAY_URL
        relay_key = RELAY_KEY
        print(f"  Relais    : {relay_url}  [OK]")
        try:
            r = requests.get(f"{relay_url}/ping", timeout=5)
            if r.status_code == 200:
                print("  Connexion : OK [OK]")
            else:
                print(f"  Connexion : HTTP {r.status_code} (bridge demarrera quand meme)")
        except:
            print("  Connexion : relais non joignable pour l'instant (normal si hors-ligne)")
    else:
        print()
        print("  ── Connexion au relais ───────────────────────")
        relay_url = input(           "  URL du relais   : ").strip().rstrip("/")
        relay_key = getpass.getpass( "  Cle secrete     : ")
        print("\n  Test de connexion...")
        try:
            r = requests.get(f"{relay_url}/ping", timeout=8)
            print("  [OK] Relais joignable !" if r.status_code == 200
                  else f"  [WARN] HTTP {r.status_code}")
        except Exception as e:
            print(f"  [WARN] {e} — bridge demarrera quand meme.")

    cfg = {
        "sv_path":   sv_path,
        "relay_url": relay_url,
        "relay_key": relay_key,
    }
    save_config(cfg)
    print("\n  Configuration terminée !\n")

# ----------------------------------------------------------------
#  Détection WoW
# ----------------------------------------------------------------
WOW_EXES = (
    "wow.exe",
    "wow-64.exe",
    "wowclassic.exe",
    "wowclassic-64.exe",
    "wow_classic.exe",
    "wow_classic_beta.exe",
    "wow_classic_ptr.exe",
)

def wow_is_running() -> bool:
    for p in psutil.process_iter(["name"]):
        try:
            if p.info["name"].lower() in WOW_EXES:
                return True
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return False

# ----------------------------------------------------------------
#  Parser SavedVariables LUA
# ----------------------------------------------------------------
def extract_table_content(content: str, key: str) -> str:
    for pattern in [
        rf'\["{re.escape(key)}"\]\s*=\s*\{{',
        rf'\b{re.escape(key)}\s*=\s*\{{',
    ]:
        m = re.search(pattern, content)
        if m:
            start = m.end()
            depth = 1
            i = start
            while i < len(content) and depth > 0:
                if content[i] == '{': depth += 1
                elif content[i] == '}': depth -= 1
                i += 1
            return content[start:i - 1]
    return ""

def parse_lua_table(content: str, table_name: str) -> list:
    key = table_name.split(".")[-1]
    raw = extract_table_content(content, key)
    results = []
    i = 0
    while i < len(raw):
        if raw[i] == '{':
            depth, j = 1, i + 1
            while j < len(raw) and depth > 0:
                if raw[j] == '{': depth += 1
                elif raw[j] == '}': depth -= 1
                j += 1
            entry_str = raw[i + 1:j - 1]
            entry = {}
            for kv in re.finditer(
                r'\["(\w+)"\]\s*=\s*("([^"]*)"|([-]?\d+)|(true|false))',
                entry_str
            ):
                k = kv.group(1)
                if   kv.group(3) is not None: entry[k] = kv.group(3)
                elif kv.group(4) is not None: entry[k] = int(kv.group(4))
                elif kv.group(5) is not None: entry[k] = (kv.group(5) == "true")
            if entry:
                results.append(entry)
            i = j
        else:
            i += 1
    return results

def parse_lua_bool_table(content: str, table_name: str) -> list:
    key = table_name.split(".")[-1]
    raw = extract_table_content(content, key)
    if not raw:
        return []
        
    results = []
    depth = 0
    i = 0
    while i < len(raw):
        if raw[i] == '{':
            depth += 1
            i += 1
        elif raw[i] == '}':
            depth -= 1
            i += 1
        elif depth == 0 and raw[i] == '[':
            # Détection d'une clé de premier niveau
            m = re.match(r'^\["([^"]+)"\]\s*=\s*', raw[i:])
            if m:
                player_name = m.group(1)
                start_val = i + m.end()
                
                # Recherche de la fin de cette valeur à la profondeur 0 (virgule ou accolade fermante de fin)
                j = start_val
                val_depth = 0
                while j < len(raw):
                    if raw[j] == '{':
                        val_depth += 1
                    elif raw[j] == '}':
                        val_depth -= 1
                        if val_depth < 0:
                            break
                    elif val_depth == 0 and raw[j] == ',':
                        break
                    j += 1
                
                val_str = raw[start_val:j].strip()
                
                if val_str.startswith("{"):
                    cls_match = re.search(r'\["class"\]\s*=\s*"([^"]+)"', val_str)
                    race_match = re.search(r'\["race"\]\s*=\s*"([^"]+)"', val_str)
                    cls = cls_match.group(1) if cls_match else None
                    race = race_match.group(1) if race_match else None
                    
                    if cls and race:
                        results.append(f"{player_name} - {cls} - {race}")
                    elif cls:
                        results.append(f"{player_name} - {cls}")
                    else:
                        results.append(player_name)
                else:
                    results.append(player_name)
                i = j
            else:
                i += 1
        else:
            i += 1
            
    return results

def parse_lua_string_table(content: str, table_name: str) -> dict:
    key = table_name.split(".")[-1]
    raw = extract_table_content(content, key)
    return dict(re.findall(r'\["([^"]+)"\]\s*=\s*"([^"]+)"', raw))

def read_sv(sv_path: str) -> dict:
    try:
        with open(sv_path, encoding="utf-8") as f:
            content = f.read()
        result = {
            "warnings":       parse_lua_table(content, "TBCHardcoreDB.warnings"),
            "deaths":         parse_lua_table(content, "TBCHardcoreDB.deaths"),
            "whitelist":      parse_lua_bool_table(content, "TBCHardcoreDB.whitelist"),
            "discordMapping": parse_lua_string_table(content, "TBCHardcoreDB.discordMapping"),
        }
        log.debug(f"SV lu : {len(result['warnings'])} warnings, "
                 f"{len(result['deaths'])} morts, "
                 f"{len(result['whitelist'])} whitelist")
        return result
    except FileNotFoundError:
        log.warning(f"SavedVariables non trouvé : {sv_path}")
        return {"warnings": [], "deaths": [], "whitelist": [], "discordMapping": {}}
    except Exception as e:
        log.error(f"Lecture SavedVariables : {e}")
        return {"warnings": [], "deaths": [], "whitelist": [], "discordMapping": {}}

# ----------------------------------------------------------------
#  Clé de déduplication pour une mort
#  Priorité : GUID (distingue les rerolls même pseudo)
#  Fallback  : nom:timestamp (anciennes entrées sans GUID)
# ----------------------------------------------------------------
def death_key(d: dict) -> str:
    guid = d.get("guid", "")
    timestamp = d.get("timestamp", "")
    if guid and guid != "":
        return f"guid:{guid}:{timestamp}"
    return f"{d.get('name')}:{timestamp}"

# ----------------------------------------------------------------
#  Clé de déduplication pour un warning
# ----------------------------------------------------------------
def warning_key(w: dict) -> str:
    return (
        f"{w.get('source', w.get('player',''))}:"
        f"{w.get('target', w.get('player',''))}:"
        f"{w.get('timestamp')}:{w.get('type','')}"
    )

# ----------------------------------------------------------------
#  Envoi d'un event au relais
# ----------------------------------------------------------------
def send_event(cfg: dict, event_type: str, payload: dict,
               discord_mapping: dict = None, retries: int = 3) -> bool:
    body = {
        "relay_key":       cfg["relay_key"],
        "type":            event_type,
        "payload":         payload,
        "discord_mapping": discord_mapping or {},
    }
    url = f"{cfg['relay_url']}/event"
    for attempt in range(retries):
        try:
            r = requests.post(url, json=body, timeout=10)
            if r.status_code == 200:
                return True
            if r.status_code == 401:
                log.error("Clé secrète incorrecte — vérifier relay_key.")
                return False
            if r.status_code == 429:
                time.sleep(2); continue
            log.error(f"Relais HTTP {r.status_code}")
        except requests.ConnectionError:
            log.warning(f"Relais injoignable (tentative {attempt+1}/{retries})")
            time.sleep(3)
        except Exception as e:
            log.error(f"Envoi event : {e}")
            time.sleep(2)
    return False

# ----------------------------------------------------------------
#  State anti-doublon local
# ----------------------------------------------------------------
STATE_FILE = BASE_DIR / "bridge_state.json"

DEFAULT_STATE = {
    "sent_warnings":    [],
    "sent_deaths":      [],
    "wl_last_snapshot": [],
}

def load_state() -> dict:
    if not STATE_FILE.exists():
        log.info("Aucun state existant — démarrage propre.")
        return {k: list(v) for k, v in DEFAULT_STATE.items()}
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        for k, v in DEFAULT_STATE.items():
            data.setdefault(k, list(v))
        log.info(
            f"State chargé — {len(data['sent_warnings'])} warnings, "
            f"{len(data['sent_deaths'])} morts déjà envoyés."
        )
        return data
    except json.JSONDecodeError as e:
        bak = STATE_FILE.with_suffix(".bak")
        log.error(f"State corrompu ({e}) — reset. Backup : {bak}")
        try:
            STATE_FILE.rename(bak)
        except Exception:
            pass
        return {k: list(v) for k, v in DEFAULT_STATE.items()}
    except Exception as e:
        log.error(f"Lecture state : {e}")
        return {k: list(v) for k, v in DEFAULT_STATE.items()}

def save_state(state: dict):
    tmp = STATE_FILE.with_suffix(".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        tmp.replace(STATE_FILE)
    except Exception as e:
        log.error(f"Sauvegarde état : {e}")
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass

# ----------------------------------------------------------------
#  Bootstrap — indexe l'historique existant au premier démarrage
#  Empêche le spam des anciennes entrées à chaque réouverture du .exe
# ----------------------------------------------------------------
def bootstrap_state(cfg: dict, state: dict) -> dict:
    if state["sent_deaths"] or state["sent_warnings"]:
        return state

    log.info("Premier démarrage — indexation de l'historique existant sans envoi...")
    data = read_sv(cfg["sv_path"])
    now  = time.time()
    # Seuil : 5 minutes. Les entrées plus anciennes sont ignorées (déjà traitées).
    # Les entrées récentes seront envoyées normalement par process().
    RECENT_THRESHOLD = 5 * 60

    skipped_deaths   = 0
    skipped_warnings = 0

    for d in data["deaths"]:
        ts = d.get("timestamp", 0)
        if (now - ts) > RECENT_THRESHOLD:
            state["sent_deaths"].append(death_key(d))
            skipped_deaths += 1

    for w in data["warnings"]:
        ts = w.get("timestamp", 0)
        if (now - ts) > RECENT_THRESHOLD:
            state["sent_warnings"].append(warning_key(w))
            skipped_warnings += 1

    state["wl_last_snapshot"] = sorted(data.get("whitelist", []))

    save_state(state)
    log.info(
        f"Historique indexé — {skipped_deaths} morts et "
        f"{skipped_warnings} warnings ignorés (>5 min). "
        f"Les entrées récentes seront envoyées immédiatement."
    )
    return state

# ----------------------------------------------------------------
#  Traitement des events
# ----------------------------------------------------------------
def process(cfg: dict, state: dict):
    data    = read_sv(cfg["sv_path"])
    mapping = data.get("discordMapping", {})

    # ── Warnings ─────────────────────────────────────────────────
    for w in data["warnings"]:
        wtype = w.get("type", "")
        key   = warning_key(w)
        log.debug(f"Clé warning : {key}")

        if key in state["sent_warnings"]:
            continue

        payload = dict(w)

        if wtype in ("WHITELISTED", "AUTO_WHITELISTED", "REMOVED_FROM_WL",
                     "MAIL_GOLD", "MAIL_NO_WL",
                     "NO_ADDON", "NOT_WHITELISTED", "GROUP_NO_WL"):
            if send_event(cfg, wtype, payload, mapping):
                state["sent_warnings"].append(key)
                save_state(state)
                log.info(f"Event envoyé : {wtype} — {w.get('player', w.get('source','?'))}")

    # ── Morts ─────────────────────────────────────────────────────
    for d in data["deaths"]:
        key = death_key(d)
        log.debug(f"Clé mort : {key}")

        if key not in state["sent_deaths"]:
            if send_event(cfg, "DEATH", d, mapping):
                state["sent_deaths"].append(key)
                save_state(state)
                log.info(f"Mort envoyée : {d.get('name')} niv {d.get('level')} (GUID: {d.get('guid','-')})")

    # ── Snapshot whitelist publique ───────────────────────────────
    current_wl = sorted(data["whitelist"])
    if current_wl != state.get("wl_last_snapshot", []):
        if send_event(cfg, "WHITELIST_SNAPSHOT", {"whitelist": current_wl}, mapping):
            state["wl_last_snapshot"] = current_wl
            save_state(state)
            log.info(f"Snapshot whitelist envoyé ({len(current_wl)} joueurs)")

# ----------------------------------------------------------------
#  Boucle principale
# ----------------------------------------------------------------
def run():
    if not config_exists():
        matches = find_saved_variables()
        if RELAY_URL and RELAY_KEY and len(matches) >= 1:
            cfg = {
                "sv_path": matches[0],
                "relay_url": RELAY_URL,
                "relay_key": RELAY_KEY,
            }
            save_config(cfg)
            log.info(f"Auto-configuration reussie avec : {matches[0]}")
        else:
            setup()

    cfg   = load_config()
    state = load_state()
    state = bootstrap_state(cfg, state)   # anti-spam au redémarrage

    was_running = False

    log.info("TBCHardcore Bridge en veille — en attente de WoW...")
    log.info(f"Relais : {cfg.get('relay_url', '?')}")

    while True:
        is_running = wow_is_running()

        if is_running and not was_running:
            log.info("WoW détecté — bridge activé.")
            was_running = True
        elif not is_running and was_running:
            log.info("WoW fermé — bridge en veille.")
            was_running = False

        if is_running:
            process(cfg, state)
            time.sleep(3)
        else:
            time.sleep(10)

if __name__ == "__main__":
    run()