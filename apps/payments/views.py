import logging

from drf_spectacular.utils import OpenApiResponse, extend_schema, inline_serializer
from rest_framework import exceptions, serializers, status, viewsets
from rest_framework.permissions import AllowAny
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.appointments.models import Appointment
from apps.core.exceptions import ManagesOwnTransactionsMixin
from apps.payments.authentication import WEBHOOK_TOKEN_HEADER, AsaasWebhookAuthentication
from apps.payments.models import Payment
from apps.payments.serializers import ChargeRequestSerializer, PaymentSerializer
from apps.payments.services.asaas_service import PaymentGatewayError, get_gateway
from apps.payments.services.payment_service import (
    ChargeNotAllowedError,
    PaymentService,
    handle_webhook_event,
)

logger = logging.getLogger(__name__)


class UnprocessableError(exceptions.APIException):
    status_code = status.HTTP_422_UNPROCESSABLE_ENTITY
    default_code = "unprocessable"


class BadGatewayError(exceptions.APIException):
    status_code = status.HTTP_502_BAD_GATEWAY
    default_detail = (
        "Falha ao comunicar com o provedor de pagamentos. Repetir a requisição é seguro."
    )
    default_code = "payment_gateway_error"


@extend_schema(
    tags=["payments"],
    summary="Gera a cobrança (com split) de uma consulta (partes da consulta ou admin)",
    description=(
        "Cria o cliente no Asaas (na primeira cobrança do paciente) e a cobrança com split: "
        "o percentual do profissional vai para a carteira dele e o restante fica com a "
        "plataforma. **Idempotente**: se a consulta já tem cobrança, devolve a existente "
        "com status 200 em vez de cobrar de novo.\n\n"
        "Nenhuma transação de banco fica aberta durante a chamada ao provedor. Em caso de "
        "falha temporária (502), a cobrança fica em `pending_gateway` e repetir a "
        "requisição é seguro: a nova tentativa procura a cobrança no provedor antes de "
        "criar outra."
    ),
    request=ChargeRequestSerializer,
    responses={
        201: PaymentSerializer,
        200: OpenApiResponse(PaymentSerializer, description="Cobrança já existente"),
        202: OpenApiResponse(
            PaymentSerializer, description="Outra requisição está registrando esta cobrança"
        ),
        422: OpenApiResponse(description="Consulta não pode ser cobrada"),
        502: OpenApiResponse(description="Falha no provedor de pagamentos (repetir é seguro)"),
    },
)
class ChargeAppointmentView(ManagesOwnTransactionsMixin, APIView):
    # Sem o mixin, o ATOMIC_REQUESTS envolveria a requisição inteira numa transação e a
    # chamada HTTP ao provedor ficaria dentro dela (os atomic() do serviço virariam só
    # savepoints). Aqui o serviço controla as transações, todas curtas e fora do HTTP.
    def post(self, request: Request, pk) -> Response:
        # Escopo antes de qualquer validação: consulta de terceiro responde 404, como uma
        # inexistente, e não chega a tocar o provedor de pagamentos.
        if not Appointment.objects.visible_to(request.user).filter(pk=pk).exists():
            raise exceptions.NotFound("Consulta não encontrada.")
        params = ChargeRequestSerializer(data=request.data)
        params.is_valid(raise_exception=True)

        service = PaymentService(get_gateway())
        try:
            outcome = service.charge_appointment(
                pk,
                billing_type=params.validated_data["billing_type"],
                due_date=params.validated_data.get("due_date"),
            )
        except Appointment.DoesNotExist as exc:
            raise exceptions.NotFound("Consulta não encontrada.") from exc
        except ChargeNotAllowedError as exc:
            raise UnprocessableError(str(exc), code=exc.code) from exc
        except PaymentGatewayError as exc:
            raise BadGatewayError() from exc

        if outcome.in_progress:
            code = status.HTTP_202_ACCEPTED
        elif outcome.created:
            code = status.HTTP_201_CREATED
        else:
            code = status.HTTP_200_OK
        return Response(PaymentSerializer(outcome.payment).data, status=code)


@extend_schema(tags=["payments"])
class PaymentViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Payment.objects.select_related("appointment")
    serializer_class = PaymentSerializer
    filterset_fields = ["status", "appointment"]
    ordering_fields = ["created_at", "due_date"]

    def get_queryset(self):
        return Payment.objects.visible_to(self.request.user).select_related("appointment")


@extend_schema(
    tags=["payments"],
    summary="Webhook do Asaas (atualiza o status das cobranças)",
    auth=[{"AsaasWebhookToken": []}],
    description=(
        f"Autenticado pelo header `{WEBHOOK_TOKEN_HEADER}` (token configurado no painel "
        "do Asaas e em `ASAAS_WEBHOOK_TOKEN`). Idempotente: eventos repetidos são ignorados."
    ),
    request=inline_serializer(
        name="AsaasWebhookEvent",
        fields={
            "id": serializers.CharField(required=False),
            "event": serializers.CharField(),
            "payment": serializers.DictField(),
        },
    ),
    responses={200: inline_serializer("WebhookAck", {"result": serializers.CharField()})},
)
class AsaasWebhookView(APIView):
    # Chamado pelo Asaas, não por usuário: sem JWT, autenticado pelo token compartilhado.
    authentication_classes = [AsaasWebhookAuthentication]
    permission_classes = [AllowAny]  # a autenticação acima já barra quem não tem o token
    throttle_classes = []

    def post(self, request: Request) -> Response:
        if not isinstance(request.data, dict):
            raise exceptions.ValidationError({"non_field_errors": ["Payload inválido."]})

        result = handle_webhook_event(request.data)
        logger.info(
            "asaas_webhook",
            extra={"event_type": str(request.data.get("event", "")), "result": result},
        )
        # 200 mesmo para eventos ignorados: erro faria o Asaas reenviar e travar a fila.
        return Response({"result": result})
