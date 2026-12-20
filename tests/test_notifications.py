import base64
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from logic.notifications import (
    AAD,
    DEFAULT_NOTIFICATION_URL,
    NOTIFICATION_URL_ENV,
    _encrypt_payload,
    load_config,
    notification_url,
    save_config,
    send_log_notification,
    verify_notification_recipient,
    RecipientVerificationError,
)


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.config_path = Path(self.temp.name) / "user_config.json"

    def test_local_backend_is_default_and_env_can_override(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(notification_url(), DEFAULT_NOTIFICATION_URL)
        with patch.dict(os.environ, {NOTIFICATION_URL_ENV: " http://localhost:9000/ "}, clear=True):
            self.assertEqual(notification_url(), "http://localhost:9000")
        with patch.dict(os.environ, {NOTIFICATION_URL_ENV: "ftp://localhost"}, clear=True):
            self.assertEqual(notification_url(), "")

    def test_remote_backend_requires_https(self):
        with patch.dict(os.environ, {NOTIFICATION_URL_ENV: "http://backend.example:8042"}, clear=True):
            self.assertEqual(notification_url(), "")
        with patch.dict(os.environ, {NOTIFICATION_URL_ENV: "https://backend.example:8042"}, clear=True):
            self.assertEqual(notification_url(), "https://backend.example:8042")

    def test_config_stores_device_key_and_reads_old_user_hash_for_migration(self):
        self.config_path.write_text('{"user_hash":"old-key","notifications_enabled":true}', encoding="utf-8")
        self.assertEqual(load_config(self.config_path), ("old-key", True))
        save_config(self.config_path, "cld_new-device-key", True)
        saved = json.loads(self.config_path.read_text(encoding="utf-8"))
        self.assertEqual(saved, {"device_key": "cld_new-device-key", "notifications_enabled": True})
        self.assertEqual(load_config(self.config_path), ("cld_new-device-key", True))

    def test_verify_uses_backend_device_key_endpoint(self):
        health = Mock(status_code=200)
        verified = Mock(status_code=200)
        with patch("logic.notifications.requests.get", return_value=health) as get, \
             patch("logic.notifications.requests.post", return_value=verified) as post:
            name = verify_notification_recipient("http://127.0.0.1:8042", "cld_example")
        self.assertEqual(name, "Устройство подключено")
        get.assert_called_once_with("http://127.0.0.1:8042/health", timeout=4)
        post.assert_called_once_with(
            "http://127.0.0.1:8042/api/v1/device/verify",
            headers={"X-Device-Key": "cld_example"},
            json={},
            timeout=6,
        )

    def test_invalid_key_has_actionable_error(self):
        with patch("logic.notifications.requests.get", return_value=Mock(status_code=200)), \
             patch("logic.notifications.requests.post", return_value=Mock(status_code=401)):
            with self.assertRaisesRegex(RecipientVerificationError, "Создай новый ключ в кабинете"):
                verify_notification_recipient("http://127.0.0.1:8042", "old-user-hash")

    def test_encrypted_envelope_matches_backend_aes_gcm_format(self):
        device_key = "cld_test-device-key"
        payload = {"sent_at": 123.0, "events": [{"level": "ERROR", "message": "masked"}]}
        envelope = _encrypt_payload(payload, device_key)
        self.assertEqual(envelope["v"], 1)
        nonce = base64.urlsafe_b64decode(envelope["nonce"])
        ciphertext = base64.urlsafe_b64decode(envelope["ciphertext"])
        key = hashlib.sha256(b"cl-logs-ingest-v1:" + device_key.encode()).digest()
        plaintext = AESGCM(key).decrypt(nonce, ciphertext, AAD)
        self.assertEqual(json.loads(plaintext), payload)

    def test_send_uses_single_encrypted_ingest_request(self):
        device_key = "cld_test-device-key"
        with patch.dict(os.environ, {NOTIFICATION_URL_ENV: "http://127.0.0.1:8042"}, clear=True), \
             patch("logic.notifications.requests.post", return_value=Mock(status_code=202)) as post:
            self.assertTrue(send_log_notification(
                "ERROR", "api_key=SECRET_VALUE", "C:\\logs\\app.log", "2026-12-05 13:00:00", device_key
            ))

        post.assert_called_once()
        url = post.call_args.args[0]
        self.assertEqual(url, "http://127.0.0.1:8042/api/v1/ingest")
        self.assertEqual(post.call_args.kwargs["headers"], {"X-Device-Key": device_key})
        envelope = post.call_args.kwargs["json"]
        key = hashlib.sha256(b"cl-logs-ingest-v1:" + device_key.encode()).digest()
        payload = json.loads(AESGCM(key).decrypt(
            base64.urlsafe_b64decode(envelope["nonce"]),
            base64.urlsafe_b64decode(envelope["ciphertext"]),
            AAD,
        ))
        self.assertEqual(payload["events"][0]["level"], "ERROR")
        self.assertIn("api_key=******", payload["events"][0]["message"])
        self.assertNotIn("SECRET_VALUE", repr(envelope))

    def test_send_returns_false_on_expired_device_or_server_error(self):
        with patch("logic.notifications.requests.post", return_value=Mock(status_code=401)):
            self.assertFalse(send_log_notification("ERROR", "message", "source", "", "cld_key"))
        with patch("logic.notifications.requests.post", side_effect=OSError("offline")):
            self.assertFalse(send_log_notification("ERROR", "message", "source", "", "cld_key"))


if __name__ == "__main__":
    unittest.main()
