from decimal import Decimal

from django.test import SimpleTestCase

from apps.payments.services.payment_service import calculate_split


class CalculateSplitTests(SimpleTestCase):
    def test_default_ten_percent(self):
        split = calculate_split(Decimal("200.00"), Decimal("10"))
        self.assertEqual(split.professional_percent, Decimal("90"))
        self.assertEqual(split.estimated_professional_amount, Decimal("180.00"))
        self.assertEqual(split.estimated_platform_amount, Decimal("20.00"))

    def test_parts_always_sum_to_total_exactly(self):
        # Valores "quebrados" em que arredondar cada parte separadamente perderia centavos.
        for value in ["199.99", "0.01", "33.33", "100.05", "12345.67"]:
            for fee in ["10", "12.5", "7.77", "0", "33.33"]:
                with self.subTest(value=value, fee=fee):
                    split = calculate_split(Decimal(value), Decimal(fee))
                    total = split.estimated_professional_amount + split.estimated_platform_amount
                    self.assertEqual(total, Decimal(value))

    def test_rounds_half_up_in_favor_of_professional(self):
        split = calculate_split(Decimal("0.05"), Decimal("10"))  # 0.045 -> 0.05
        self.assertEqual(split.estimated_professional_amount, Decimal("0.05"))
        self.assertEqual(split.estimated_platform_amount, Decimal("0.00"))

    def test_zero_fee_sends_everything_to_professional(self):
        split = calculate_split(Decimal("100.00"), Decimal("0"))
        self.assertEqual(split.estimated_professional_amount, Decimal("100.00"))

    def test_invalid_fee_is_rejected(self):
        for fee in ["-1", "100", "150"]:
            with self.subTest(fee=fee), self.assertRaises(ValueError):
                calculate_split(Decimal("100"), Decimal(fee))
