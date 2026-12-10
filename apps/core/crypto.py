"""Proteção de dados pessoais em repouso: criptografia reversível + blind index.

Dois mecanismos complementares, com chaves diferentes e fora do banco:

- **Criptografia reversível (Fernet = AES-128-CBC + HMAC-SHA256, autenticada):** guarda o
  valor de forma que só a aplicação, com a chave, consegue lê-lo de volta (necessário para
  enviar o CPF ao Asaas e exibi-lo mascarado). Cada criptografia usa um IV aleatório, então
  o mesmo CPF gera textos cifrados diferentes: o texto cifrado não serve para busca nem
  para unicidade.
- **Blind index (HMAC-SHA256 com chave secreta):** valor determinístico, indexado e com
  `UNIQUE`, que permite garantir unicidade e fazer busca exata sem guardar o dado puro.
  Sem a chave, o índice não pode ser recalculado a partir de um CPF candidato.

Rotação: `FIELD_ENCRYPTION_KEYS` aceita várias chaves (a primeira cifra; todas decifram),
via `MultiFernet`. O comando `rotate_patient_crypto` recifra tudo com a chave atual.
"""

import hashlib
import hmac
from functools import cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


class DecryptionError(Exception):
    """Texto cifrado inválido ou cifrado com uma chave que não está mais configurada."""


@cache
def _cipher(keys: tuple[str, ...]) -> MultiFernet:
    if not keys:
        raise ImproperlyConfigured("FIELD_ENCRYPTION_KEYS não configurada.")
    try:
        return MultiFernet([Fernet(key) for key in keys])
    except ValueError as exc:  # a mensagem do Fernet não contém a chave
        raise ImproperlyConfigured(
            "FIELD_ENCRYPTION_KEYS inválida: cada chave deve ser Fernet (32 bytes em base64)."
        ) from exc


def _current_cipher() -> MultiFernet:
    return _cipher(tuple(settings.FIELD_ENCRYPTION_KEYS))


def encrypt(value: str) -> str:
    return _current_cipher().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _current_cipher().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise DecryptionError("Não foi possível decifrar o valor.") from exc


def rotate(token: str) -> str:
    """Recifra com a chave atual (a primeira da lista), mantendo o valor."""
    try:
        return _current_cipher().rotate(token.encode()).decode()
    except InvalidToken as exc:
        raise DecryptionError("Não foi possível decifrar o valor.") from exc


def blind_index(value: str, *, purpose: str) -> str:
    """HMAC-SHA256 hexadecimal de `value`.

    `purpose` separa domínios (ex.: "patient.cpf"): o mesmo valor em campos diferentes
    gera índices diferentes, então não dá para cruzar tabelas pelo índice.
    """
    key = settings.BLIND_INDEX_KEY
    if not key:
        raise ImproperlyConfigured("BLIND_INDEX_KEY não configurada.")
    message = f"{purpose}:{value}".encode()
    return hmac.new(key.encode(), message, hashlib.sha256).hexdigest()
