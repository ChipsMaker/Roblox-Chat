import secrets
import base64
import hashlib
import re

MAIN_SERVER_URL = ""
BACKUP_SERVER_URL = ""
SERVER_URL = MAIN_SERVER_URL
SERVERS_DATA = {
    MAIN_SERVER_URL: "Основной сервер",
    BACKUP_SERVER_URL: "Резервный сервер",
}
SERVER_URLS = [MAIN_SERVER_URL, BACKUP_SERVER_URL]
VERSION = "1.1.1"
GITHUB_REPO = "ChipsMaker/Roblox-Chat"

ROOM_KEY_LENGTHS = (12, 22)
_ROOM_KEY_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")


def is_valid_room_key(value: str) -> bool:
    return (
        isinstance(value, str)
        and len(value) in ROOM_KEY_LENGTHS
        and _ROOM_KEY_PATTERN.fullmatch(value) is not None
    )


def generate_room_key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(16)).decode().rstrip("=")


def room_code_from_key(room_key: str) -> str:
    return hashlib.sha256(room_key.encode()).hexdigest()[:32]


def version_key(value: str):
    match = re.search(r"(\d+)\.(\d+)\.(\d+)", str(value or ""))
    return tuple(int(part) for part in match.groups()) if match else (0, 0, 0)
