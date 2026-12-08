from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from apps.professionals.validators import normalize_contact


class NormalizeContactTests(SimpleTestCase):
    def test_email_is_lowercased(self):
        self.assertEqual(normalize_contact("  Ana@Clinica.COM "), "ana@clinica.com")

    def test_phone_formats_are_normalized_to_e164(self):
        cases = {
            "(11) 91234-5678": "+5511912345678",
            "11912345678": "+5511912345678",
            "+55 11 91234-5678": "+5511912345678",
            "5511912345678": "+5511912345678",
            "(21) 3456-7890": "+552134567890",  # fixo
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(normalize_contact(raw), expected)

    def test_invalid_values_are_rejected(self):
        invalid = [
            "123",
            "ana@",
            "@clinica.com",
            "(01) 91234-5678",  # DDD não começa com 0
            "(11) 81234-5678",  # celular deve começar com 9
            "(11) 1234-5678",  # fixo não começa com 1
            "11 91234-5678 ramal",
            "<script>",
        ]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                normalize_contact(value)
