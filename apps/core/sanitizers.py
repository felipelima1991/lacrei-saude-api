"""Sanitização de texto livre contra XSS armazenado.

Estratégia: a API armazena **texto puro**, nunca HTML. Toda tag é removida.

Detalhe importante: `nh3.clean` escapa entidades (`&` vira `&amp;`). Usado de forma ingênua,
corromperia dados legítimos ("Rua A & B") e causaria escape duplo no frontend. Por isso
alternamos `clean` -> `unescape` até o texto estabilizar (ponto fixo). Isso também neutraliza
payloads codificados como `&lt;script&gt;`, que viram `<script>` e são removidos na
iteração seguinte.

O frontend continua responsável por escapar na renderização (defesa em profundidade).
"""

import html
import re
import unicodedata

import nh3

_MAX_PASSES = 5
# Caracteres de controle, exceto \t \n \r (preservados em textos longos como observações).
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_INLINE_WHITESPACE = re.compile(r"[ \t]+")


def sanitize_text(value: str, *, multiline: bool = False) -> str:
    """Remove HTML, caracteres de controle e espaços redundantes."""
    text = unicodedata.normalize("NFC", value)
    text = _CONTROL_CHARS.sub("", text)

    for _ in range(_MAX_PASSES):
        cleaned = html.unescape(nh3.clean(text, tags=set()))
        if cleaned == text:
            break
        text = cleaned
    else:  # não estabilizou: entrada adversarial com aninhamento profundo
        text = html.unescape(nh3.clean(text, tags=set())).replace("<", "").replace(">", "")

    if multiline:
        lines = (_INLINE_WHITESPACE.sub(" ", line).strip() for line in text.splitlines())
        return "\n".join(lines).strip()
    return " ".join(text.split())
