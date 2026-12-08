from django.test import SimpleTestCase

from apps.core.sanitizers import sanitize_text


class SanitizeTextTests(SimpleTestCase):
    def test_removes_script_tag_and_its_content(self):
        self.assertEqual(sanitize_text("<script>alert(1)</script>Dra. Ana"), "Dra. Ana")

    def test_removes_event_handler_payload(self):
        self.assertEqual(sanitize_text('<img src=x onerror="alert(1)">ok'), "ok")

    def test_keeps_text_of_inline_tags(self):
        self.assertEqual(sanitize_text("Psicóloga <b>clínica</b>"), "Psicóloga clínica")

    def test_regression_ampersand_is_not_html_encoded(self):
        # Bug encontrado na Fase 2: nh3.clean sozinho gravaria "Rua A &amp; B".
        self.assertEqual(sanitize_text("Rua A & B, 10"), "Rua A & B, 10")

    def test_entity_encoded_script_is_neutralized(self):
        # &lt;script&gt; vira <script> no unescape e é removido na passada seguinte.
        self.assertEqual(sanitize_text("&lt;script&gt;alert(1)&lt;/script&gt;"), "")

    def test_double_encoded_payload_is_neutralized(self):
        value = "&amp;lt;script&amp;gt;alert(1)&amp;lt;/script&amp;gt;Oi"
        self.assertEqual(sanitize_text(value), "Oi")

    def test_comparison_operators_survive(self):
        self.assertEqual(sanitize_text("a < b > c"), "a < b > c")

    def test_sql_payload_is_kept_as_plain_text(self):
        # SQLi não é papel do sanitizador (o ORM parametriza); o texto deve ficar intacto.
        payload = "Robert'); DROP TABLE professionals;--"
        self.assertEqual(sanitize_text(payload), payload)

    def test_collapses_whitespace_in_single_line(self):
        self.assertEqual(sanitize_text("  Ana \t  Silva \n "), "Ana Silva")

    def test_multiline_keeps_line_breaks(self):
        self.assertEqual(
            sanitize_text("Linha 1  \n\n  Linha   2", multiline=True), "Linha 1\n\nLinha 2"
        )

    def test_removes_control_characters(self):
        self.assertEqual(sanitize_text("Ana\x00\x07 Silva\x1b"), "Ana Silva")

    def test_unicode_is_normalized_nfc(self):
        decomposed = "José"  # "José" com acento combinante
        self.assertEqual(sanitize_text(decomposed), "José")

    def test_deeply_nested_encoding_never_leaves_angle_brackets(self):
        payload = "&" + "amp;" * 10 + "lt;script&gt;x"
        result = sanitize_text(payload)
        self.assertNotIn("<", result)
        self.assertNotIn(">", result)
