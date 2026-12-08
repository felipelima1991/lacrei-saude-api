from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from apps.core.testing import valid_cpf
from apps.patients.validators import mask_cpf, normalize_cpf


class CPFTests(SimpleTestCase):
    def test_accepts_formatted_and_unformatted(self):
        self.assertEqual(normalize_cpf("529.982.247-25"), "52998224725")
        self.assertEqual(normalize_cpf(" 52998224725 "), "52998224725")

    def test_test_factory_generates_valid_cpfs(self):
        for seed in range(50):
            with self.subTest(seed=seed):
                cpf = valid_cpf(seed)
                self.assertEqual(normalize_cpf(cpf), cpf)

    def test_rejects_invalid(self):
        invalid = [
            "529.982.247-24",  # dígito verificador errado
            "111.111.111-11",  # sequência repetida passa no cálculo mas é inválida
            "000.000.000-00",
            "123",
            "5299822472",  # 10 dígitos
            "abc.def.ghi-jk",
            "529-982-247-25",  # separadores fora do padrão
        ]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                normalize_cpf(value)

    def test_mask_hides_first_and_last_digits(self):
        self.assertEqual(mask_cpf("52998224725"), "***.982.247-**")
