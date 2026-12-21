"""快照密钥独立于模型凭据用途，认证后才解压。"""

import base64
import gzip
import hashlib
import json

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from compass_agent.context_security.redactor import storage_value


def cipher(key):
    if not key:
        raise ValueError("snapshot key unavailable")
    material = HKDF(
        algorithm=hashes.SHA256(), length=32, salt=None, info=b"compass-context-snapshot-v1"
    ).derive(key.encode())
    return Fernet(base64.urlsafe_b64encode(material))


def encrypt_payload(key, payload):
    data = json.dumps(
        storage_value(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    return cipher(key).encrypt(gzip.compress(data)), hashlib.sha256(data).hexdigest()


def decrypt_payload(key, row):
    data = gzip.decompress(cipher(key).decrypt(row.ciphertext))
    if hashlib.sha256(data).hexdigest() != row.content_sha256:
        raise ValueError("snapshot digest mismatch")
    payload = json.loads(data)
    if payload["snapshot_ref"] != row.snapshot_ref:
        raise ValueError("snapshot binding mismatch")
    return payload
