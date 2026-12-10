"""Autorização por perfil e por objeto (proteção contra BOLA/IDOR).

Perfis:
- admin: usuário com `is_staff`. Vê e gerencia tudo.
- profissional: usuário vinculado a um `Professional` (`user.professional_profile`).
- paciente: usuário vinculado a um `Patient` (`user.patient_profile`).
Um mesmo usuário pode ter os dois vínculos; as permissões se somam.

A autorização tem duas camadas, sempre nesta ordem:
1. Escopo (`get_queryset` com `visible_to(user)`): define o que o usuário pode SABER que
   existe. Um registro fora do escopo responde 404, igual a um registro inexistente, para
   não revelar que ele existe (nem permitir enumerar IDs).
2. Ação (`has_permission` / `has_object_permission` e regras de campo nos serializers):
   define o que o usuário pode FAZER com o que vê. Ação proibida responde 403.
"""

from django.core.exceptions import ObjectDoesNotExist
from rest_framework.permissions import SAFE_METHODS, BasePermission


def is_admin(user) -> bool:
    return bool(user and user.is_authenticated and user.is_staff)


def _profile(user, attr: str):
    if not (user and user.is_authenticated):
        return None
    try:
        return getattr(user, attr)
    except ObjectDoesNotExist:
        return None


def professional_profile(user):
    """O `Professional` vinculado ao usuário, ou None."""
    return _profile(user, "professional_profile")


def patient_profile(user):
    """O `Patient` vinculado ao usuário, ou None."""
    return _profile(user, "patient_profile")


def request_user(serializer):
    """Usuário da requisição a partir do contexto do serializer (None fora de uma view)."""
    request = serializer.context.get("request")
    return getattr(request, "user", None)


def owns(user, obj) -> bool:
    """O registro (profissional ou paciente) é o cadastro do próprio usuário."""
    return bool(user and user.is_authenticated and obj.user_id == user.pk)


class AdminCreatesAndDeletes(BasePermission):
    """Diretórios de cadastro (profissionais, pacientes).

    - Leitura: qualquer autenticado, dentro do escopo do `get_queryset`.
    - Criar e excluir: só admin.
    - Editar: admin ou o dono do cadastro (`obj.user`).
    """

    message = "Seu perfil não tem permissão para esta ação."

    def has_permission(self, request, view) -> bool:
        if request.method in SAFE_METHODS:
            return True
        if view.action in {"create", "destroy"}:
            return is_admin(request.user)
        return True

    def has_object_permission(self, request, view, obj) -> bool:
        if request.method in SAFE_METHODS:
            return True
        return is_admin(request.user) or owns(request.user, obj)


class AppointmentPermission(BasePermission):
    """Consultas.

    - Leitura e edição: as partes (paciente e profissional da consulta) e o admin. O escopo
      do `get_queryset` já garante que só as partes enxergam a consulta; as regras de campo
      (quem muda valor, status, partes) ficam no serializer.
    - Criar: admin ou quem tem perfil de paciente ou profissional.
    - Excluir: só admin. As partes cancelam pelo status, preservando o histórico.
    """

    message = "Seu perfil não tem permissão para esta ação."

    def has_permission(self, request, view) -> bool:
        user = request.user
        if view.action == "create":
            return is_admin(user) or bool(professional_profile(user) or patient_profile(user))
        return True

    def has_object_permission(self, request, view, obj) -> bool:
        if view.action == "destroy":
            return is_admin(request.user)
        return True
