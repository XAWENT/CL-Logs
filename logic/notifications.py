"""Adapter between the original CL-Logs desktop analyzer and the local backend.

The backend accepts only device-key authenticated, AES-GCM encrypted ingest
requests. This module deliberately does not use the removed /send API.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import time
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

import requests
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from log_parser.redaction import mask_sensitive


NOTIFICATION_CONFIG = Path("user_config.json")
NOTIFICATION_URL_ENV = "CL_LOGS_NOTIFICATION_URL"
DEFAULT_NOTIFICATION_URL = "http://127.0.0.1:8042"
NOTIFICATION_URL_REQUIRED = (
    f"Не удалось определить адрес backend. По умолчанию используется "
    f"{DEFAULT_NOTIFICATION_URL}; переопределение — {NOTIFICATION_URL_ENV}."
)
AAD = b"CL-Logs-Ingest-v1"


class RecipientVerificationError(Exception):
    pass


def notification_url():
    url = os.environ.get(NOTIFICATION_URL_ENV, DEFAULT_NOTIFICATION_URL).strip()
    try:
        parts = urlsplit(url)
        port = parts.port
        hostname = parts.hostname or ""
        is_loopback = hostname.lower() == "localhost"
        try:
            is_loopback = is_loopback or ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            pass
        secure_transport = parts.scheme == "https" or (parts.scheme == "http" and is_loopback)
        if (
            secure_transport
            and hostname
            and parts.username is None
            and parts.password is None
            and port != 0
            and not ("?" in url or "#" in url or any(char.isspace() for char in url))
        ):
            return url.rstrip("/")
    except ValueError:
        pass
    return ""


def load_config(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "", False

    if not isinstance(data, dict):
        return "", False
    
    
    
    device_key = data.get("device_key", data.get("user_hash", ""))
    if not isinstance(device_key, str):
        return "", False
    device_key = device_key.strip()
    enabled = data.get("notifications_enabled", True) is True
    return device_key, bool(device_key) and enabled


def save_config(path, device_key, enabled):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"device_key": device_key, "notifications_enabled": bool(enabled)}
    temp = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    temporary_path = Path(temp.name)
    try:
        with temp:
            json.dump(data, temp, indent=4, ensure_ascii=False)
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def _error_text(response):
    try:
        data = response.json()
    except (ValueError, AttributeError):
        return ""
    if isinstance(data, dict):
        return str(data.get("error") or data.get("message") or "")[:300]
    return ""


def verify_notification_recipient(base_url, device_key):
    """Check that the provided device key is active on this backend."""
    if not base_url:
        raise RecipientVerificationError(NOTIFICATION_URL_REQUIRED)
    device_key = str(device_key or "").strip()
    if not device_key:
        raise RecipientVerificationError("Вставь ключ устройства из личного кабинета CL-Logs.")

    headers = {"X-Device-Key": device_key}
    try:
        health = requests.get(f"{base_url}/health", timeout=4)
        if not 200 <= health.status_code < 300:
            raise RecipientVerificationError(
                "Локальный backend недоступен. Запусти start_local_windows.bat."
            )
        response = requests.post(
            f"{base_url}/api/v1/device/verify",
            headers=headers,
            json={},
            timeout=6,
        )
    except requests.Timeout as exc:
        raise RecipientVerificationError("Таймаут подключения к локальному backend.") from exc
    except requests.RequestException as exc:
        raise RecipientVerificationError(
            "Не удалось подключиться к backend. Проверь, запущен ли он на 127.0.0.1:8042."
        ) from exc

    if response.status_code == 401:
        raise RecipientVerificationError(
            "Ключ устройства не принят. Создай новый ключ в кабинете → «Устройства и ключи»."
        )
    if response.status_code == 404:
        raise RecipientVerificationError(
            "Backend не нашёл устройство или маршрут проверки (HTTP 404). "
            "Проверь адрес и версию Backend."
        )
    if not 200 <= response.status_code < 300:
        detail = _error_text(response)
        raise RecipientVerificationError(
            f"Backend вернул HTTP {response.status_code}" + (f": {detail}" if detail else "")
        )
    return "Устройство подключено"


def _encrypt_payload(payload, device_key):
    key = hashlib.sha256(
        b"cl-logs-ingest-v1:" + device_key.encode("utf-8")
    ).digest()
    nonce = os.urandom(12)
    plaintext = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, AAD)
    return {
        "v": 1,
        "nonce": base64.urlsafe_b64encode(nonce).decode("ascii"),
        "ciphertext": base64.urlsafe_b64encode(ciphertext).decode("ascii"),
    }


def send_log_notification(level, message, source, timestamp, device_key):
    """Send one encrypted event to /api/v1/ingest.

    Backend persists the event and sends a security email for ERROR/CRITICAL
    levels. The desktop client therefore makes one request per event only.
    """
    base_url = notification_url()
    device_key = str(device_key or "").strip()
    if not base_url or not device_key:
        return False

    try:
        safe_level, safe_message, safe_source, safe_timestamp = (
            mask_sensitive(str(value or ""))
            for value in (level, message, source, timestamp)
        )
        payload = {
            "sent_at": time.time(),
            "events": [{
                "level": safe_level.upper()[:16],
                "message": safe_message[:8000],
                "source": safe_source[:255],
                "timestamp": safe_timestamp[:64],
            }],
        }
        envelope = _encrypt_payload(payload, device_key)
        response = requests.post(
            f"{base_url}/api/v1/ingest",
            headers={"X-Device-Key": device_key},
            json=envelope,
            timeout=12,
        )
        return response.status_code == 202
    except (requests.RequestException, OSError, ValueError, TypeError):
        return False
