"""Run locally once. Output belongs in .env/hosting secrets, never Git."""

import base64

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


def encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


if __name__ == "__main__":
    key = ec.generate_private_key(ec.SECP256R1())
    print("TOKEN_ENCRYPTION_KEY=" + Fernet.generate_key().decode())
    print("VAPID_PRIVATE_KEY=" + encode(key.private_numbers().private_value.to_bytes(32, "big")))
    print(
        "VAPID_PUBLIC_KEY="
        + encode(key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint))
    )
