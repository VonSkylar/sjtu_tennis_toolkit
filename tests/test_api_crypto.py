import base64
import unittest

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from sjtu_tennis_toolkit.api.crypto import (
    SCHOOL_RSA_PUBLIC_KEY_B64,
    aes_gcm_encrypt,
    generate_session_key,
    js_json,
    rsa_encrypt_b64,
)


class ApiCryptoTest(unittest.TestCase):
    def test_aes_gcm_encrypt_round_trip_and_format(self) -> None:
        key = "ABCDEFGH12345678"
        iv = b"\x01\x02\x03\x04\x05\x06\x07\x08\x09\x0a\x0b\x0c"
        plain = js_json({"hello": "世界", "spaces": [{"venuePrice": 40}]})

        encoded = aes_gcm_encrypt(plain, key, iv=iv)
        parts = encoded.split(".")
        self.assertEqual(len(parts), 2)

        decoded_iv = base64.b64decode(parts[0])
        decoded_ct = base64.b64decode(parts[1])
        self.assertEqual(len(decoded_iv), 12)
        self.assertEqual(decoded_iv, iv)
        self.assertEqual(len(decoded_ct), len(plain.encode("utf-8")) + 16)

        decrypted = AESGCM(key.encode("utf-8")).decrypt(decoded_iv, decoded_ct, None)
        self.assertEqual(decrypted.decode("utf-8"), plain)

    def test_rsa_encrypt_round_trip_with_generated_keypair(self) -> None:
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public_der = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.DER,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        public_b64 = base64.b64encode(public_der).decode("ascii")

        ciphertext_b64 = rsa_encrypt_b64("ABCDEFGH12345678", public_key_b64=public_b64)
        ciphertext = base64.b64decode(ciphertext_b64)
        self.assertEqual(len(ciphertext), 256)

        plaintext = private_key.decrypt(ciphertext, padding.PKCS1v15())
        self.assertEqual(plaintext.decode("utf-8"), "ABCDEFGH12345678")

    def test_default_school_rsa_public_key_produces_256_bytes(self) -> None:
        ciphertext_b64 = rsa_encrypt_b64("1795424821911", SCHOOL_RSA_PUBLIC_KEY_B64)
        self.assertEqual(len(base64.b64decode(ciphertext_b64)), 256)

    def test_generate_session_key_length_and_no_zero(self) -> None:
        allowed = set("123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ")
        for _ in range(50):
            key = generate_session_key()
            self.assertEqual(len(key), 16)
            self.assertNotIn("0", key)
            self.assertTrue(set(key).issubset(allowed))


if __name__ == "__main__":
    unittest.main()
