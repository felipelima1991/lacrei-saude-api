from rest_framework import serializers

from apps.core.sanitizers import sanitize_text


class SanitizedCharField(serializers.CharField):
    """CharField que sanitiza a entrada ANTES das validações de tamanho/obrigatoriedade.

    Assim, um payload como `<script></script>` vira string vazia e é rejeitado como
    campo obrigatório, em vez de passar como "preenchido".
    """

    def __init__(self, *, multiline: bool = False, **kwargs):
        self.multiline = multiline
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        value = sanitize_text(value, multiline=self.multiline)
        if not value and not self.allow_blank:
            self.fail("blank")
        return value
