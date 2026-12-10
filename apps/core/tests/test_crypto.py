import os
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from apps.core.crypto import DecryptionError, blind_index, decrypt, encrypt, rotate

BASE_DIR = Path(__file__).resolve().parents[3]
OLD_KEY = "dGVzdC1vbmx5LW9sZC1rZXktZm9yLXJvdGF0aW9uISE="
CURRENT_KEY = "dGVzdC1vbmx5LWZlcm5ldC1rZXktbm90LXNlY3JldCE="


class EncryptionTests(SimpleTestCase):
    def test_round_trip(self):
        self.assertEqual(decrypt(encrypt("52998224725")), "52998224725")

    def test_ciphertext_hides_value_and_is_randomized(self):
        first, second = encrypt("52998224725"), encrypt("52998224725")
        self.assertNotIn("52998224725", first)
        self.assertNotEqual(first, second)  # IV aleatório: não serve para busca

    def test_tampered_ciphertext_is_rejected(self):
        token = encrypt("52998224725")
        tampered = token[:-4] + ("AAAA" if token[-4:] != "AAAA" else "BBBB")
        with self.assertRaises(DecryptionError):
            decrypt(tampered)

    def test_unknown_key_cannot_decrypt(self):
        foreign = Fernet(Fernet.generate_key()).encrypt(b"52998224725").decode()
        with self.assertRaises(DecryptionError):
            decrypt(foreign)

    def test_rotation_keeps_old_tokens_readable_and_reencrypts_with_new_key(self):
        with override_settings(FIELD_ENCRYPTION_KEYS=[OLD_KEY]):
            old_token = encrypt("52998224725")
        with override_settings(FIELD_ENCRYPTION_KEYS=[CURRENT_KEY, OLD_KEY]):
            self.assertEqual(decrypt(old_token), "52998224725")
            new_token = rotate(old_token)
        with override_settings(FIELD_ENCRYPTION_KEYS=[CURRENT_KEY]):
            self.assertEqual(decrypt(new_token), "52998224725")
            with self.assertRaises(DecryptionError):
                decrypt(old_token)
            with self.assertRaises(DecryptionError):
                rotate(old_token)

    @override_settings(FIELD_ENCRYPTION_KEYS=[])
    def test_missing_key_fails_loudly(self):
        with self.assertRaises(ImproperlyConfigured):
            encrypt("52998224725")

    @override_settings(FIELD_ENCRYPTION_KEYS=["nao-e-uma-chave-fernet"])
    def test_invalid_key_fails_without_echoing_it(self):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            encrypt("52998224725")
        self.assertNotIn("nao-e-uma-chave-fernet", str(ctx.exception))


class BlindIndexTests(SimpleTestCase):
    def test_deterministic_hex_sha256(self):
        index = blind_index("52998224725", purpose="patient.cpf")
        self.assertEqual(index, blind_index("52998224725", purpose="patient.cpf"))
        self.assertRegex(index, r"^[0-9a-f]{64}$")
        self.assertNotIn("52998224725", index)

    def test_purpose_separates_domains(self):
        self.assertNotEqual(
            blind_index("52998224725", purpose="patient.cpf"),
            blind_index("52998224725", purpose="professional.cpf"),
        )

    def test_depends_on_secret_key(self):
        a = blind_index("52998224725", purpose="patient.cpf")
        with override_settings(BLIND_INDEX_KEY="another-secret-key-with-at-least-32-chars"):
            self.assertNotEqual(a, blind_index("52998224725", purpose="patient.cpf"))

    @override_settings(BLIND_INDEX_KEY="")
    def test_missing_key_fails_loudly(self):
        with self.assertRaises(ImproperlyConfigured):
            blind_index("52998224725", purpose="patient.cpf")


class ProductionKeyGuardTests(SimpleTestCase):
    """config.settings.prod se recusa a subir sem chaves próprias."""

    def load_prod_settings(self, **overrides):
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in {"FIELD_ENCRYPTION_KEYS", "BLIND_INDEX_KEY"}
        }
        env.update(
            DJANGO_SETTINGS_MODULE="config.settings.prod",
            DJANGO_SECRET_KEY="prod-guard-test-secret-key-0123456789abcdefghijklmnopqrstuv",
            DATABASE_URL="sqlite:////tmp/prod-guard.db",
            **overrides,
        )
        code = (
            "import os, django; django.setup(); from django.conf import settings; "
            "print('ok', getattr(settings, os.environ.get('PRINT_SETTING', 'DEBUG')))"
        )
        return subprocess.run(  # noqa: S603 — comando fixo, sem entrada externa
            [sys.executable, "-c", code],
            cwd=BASE_DIR,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def test_refuses_missing_keys(self):
        result = self.load_prod_settings()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FIELD_ENCRYPTION_KEYS", result.stderr)

    def test_refuses_dev_encryption_key(self):
        result = self.load_prod_settings(
            FIELD_ENCRYPTION_KEYS=CURRENT_KEY, BLIND_INDEX_KEY="x" * 64
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FIELD_ENCRYPTION_KEYS", result.stderr)

    def test_refuses_short_blind_index_key(self):
        result = self.load_prod_settings(
            FIELD_ENCRYPTION_KEYS=Fernet.generate_key().decode(), BLIND_INDEX_KEY="curta"
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("BLIND_INDEX_KEY", result.stderr)

    def test_starts_with_own_keys(self):
        result = self.load_prod_settings(
            FIELD_ENCRYPTION_KEYS=Fernet.generate_key().decode(), BLIND_INDEX_KEY="k" * 64
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ok", result.stdout)


class ProductionAsaasGuardTests(ProductionKeyGuardTests.__bases__[0]):
    """Com ASAAS_GATEWAY=http, produção exige chave do ambiente certo e webhook forte."""

    load_prod_settings = ProductionKeyGuardTests.load_prod_settings
    keys = {"FIELD_ENCRYPTION_KEYS": Fernet.generate_key().decode(), "BLIND_INDEX_KEY": "k" * 64}

    def run_with(self, **asaas):
        return self.load_prod_settings(ASAAS_GATEWAY="http", **self.keys, **asaas)

    def test_refuses_production_key_against_sandbox_url(self):
        result = self.run_with(
            ASAAS_API_URL="https://api-sandbox.asaas.com/v3",
            ASAAS_API_KEY="$aact_prod_x",
            ASAAS_WEBHOOK_TOKEN="w" * 32,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ASAAS_API_KEY", result.stderr)

    def test_refuses_short_webhook_token(self):
        result = self.run_with(
            ASAAS_API_URL="https://api-sandbox.asaas.com/v3",
            ASAAS_API_KEY="$aact_hmlg_x",
            ASAAS_WEBHOOK_TOKEN="curto",
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("ASAAS_WEBHOOK_TOKEN", result.stderr)

    def test_accepts_consistent_sandbox_configuration(self):
        result = self.run_with(
            ASAAS_API_URL="https://api-sandbox.asaas.com/v3",
            ASAAS_API_KEY="$aact_hmlg_x",
            ASAAS_WEBHOOK_TOKEN="w" * 32,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_dollar_prefixed_key_is_read_verbatim(self):
        """Regressão: o django-environ interpretava "$aact_..." como referência a outra
        variável e a chave virava string vazia."""
        result = self.load_prod_settings(
            **self.keys,
            ASAAS_API_KEY="$aact_hmlg_abc",
            PRINT_SETTING="ASAAS_API_KEY",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("$aact_hmlg_abc", result.stdout)
