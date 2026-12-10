"""Cobrança sem transação aberta durante o HTTP: estados, retomada e reconciliação."""

import threading
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.db import DatabaseError, connection, connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from apps.appointments.models import Appointment
from apps.core.testing import AuthenticatedAPITestCase, make_admin, make_appointment
from apps.patients.models import Patient
from apps.payments.models import Payment, WebhookEvent
from apps.payments.services.asaas_service import MockAsaasGateway, PaymentGatewayError
from apps.payments.services.payment_service import PaymentService, handle_webhook_event

Status = Payment.Status


def charge_url(appointment) -> str:
    return f"/api/v1/appointments/{appointment.pk}/charge/"


class LostResponseGateway(MockAsaasGateway):
    """O provedor cria a cobrança, mas a resposta se perde (timeout de leitura)."""

    def __init__(self, failures: int = 1):
        super().__init__()
        self.failures = failures

    def create_charge(self, charge):
        result = super().create_charge(charge)
        if self.failures:
            self.failures -= 1
            raise PaymentGatewayError("Tempo esgotado no provedor.", retryable=True)
        return result


class DownGateway(MockAsaasGateway):
    """Provedor fora do ar: nada é criado."""

    def __init__(self, failures: int = 1):
        super().__init__()
        self.failures = failures

    def create_charge(self, charge):
        if self.failures:
            self.failures -= 1
            raise PaymentGatewayError("Provedor indisponível.", retryable=True)
        return super().create_charge(charge)


class RejectingGateway(MockAsaasGateway):
    def create_charge(self, charge):
        raise PaymentGatewayError("recusado", codes=("invalid_walletId",), retryable=False)


class NoTransactionDuringHttpTests(TransactionTestCase):
    """O ponto central do item 5: nenhuma transação aberta e nenhum lock durante o HTTP."""

    def test_gateway_runs_outside_any_transaction_and_without_locks(self):
        appointment = make_appointment()
        observed = {}

        def lock_appointment_from_another_connection():
            try:
                with transaction.atomic():
                    # NOWAIT: falha na hora se a linha estiver travada por outra transação.
                    Appointment.objects.select_for_update(nowait=True).get(pk=appointment.pk)
                observed["lock"] = "free"
            except DatabaseError:
                observed["lock"] = "held"
            finally:
                connections.close_all()

        class SpyGateway(MockAsaasGateway):
            def create_charge(self, charge):
                observed["in_atomic_block"] = connection.in_atomic_block
                probe = threading.Thread(target=lock_appointment_from_another_connection)
                probe.start()
                probe.join(timeout=10)
                return super().create_charge(charge)

        client = APIClient()
        token = RefreshToken.for_user(make_admin()).access_token
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
        with mock.patch("apps.payments.views.get_gateway", return_value=SpyGateway()):
            response = client.post(charge_url(appointment), {}, format="json")

        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(observed, {"in_atomic_block": False, "lock": "free"})


@override_settings(ASAAS_GATEWAY="mock")
class RecoveryTests(AuthenticatedAPITestCase):
    def charge(self, appointment, gateway):
        with mock.patch("apps.payments.views.get_gateway", return_value=gateway):
            return self.client.post(charge_url(appointment), {}, format="json")

    def create_calls(self, gateway):
        return sum(1 for name, _ in gateway.calls if name == "create_charge")

    def test_lost_response_is_recovered_without_charging_twice(self):
        appointment = make_appointment()
        gateway = LostResponseGateway()

        first = self.charge(appointment, gateway)
        self.assert_error(first, 502, "payment_gateway_error")
        self.assertEqual(Payment.objects.get().status, Status.PENDING_GATEWAY)

        second = self.charge(appointment, gateway)
        self.assertEqual(second.status_code, 201, second.content)
        body = second.json()
        self.assertEqual(body["status"], "awaiting_payment")
        self.assertEqual(body["external_id"], gateway.charges[str(appointment.pk)].external_id)
        # A segunda tentativa procurou antes de criar: o provedor tem UMA cobrança.
        self.assertEqual(self.create_calls(gateway), 1)
        self.assertEqual(Payment.objects.get().gateway_attempts, 2)

    def test_retry_creates_when_first_attempt_never_reached_provider(self):
        appointment = make_appointment()
        gateway = DownGateway()
        self.assert_error(self.charge(appointment, gateway), 502)
        second = self.charge(appointment, gateway)
        self.assertEqual(second.status_code, 201, second.content)
        self.assertIn(("find_charge", str(appointment.pk)), gateway.calls)
        self.assertEqual(len(gateway.charges), 1)

    def test_rejection_marks_failed_and_allows_a_new_attempt(self):
        appointment = make_appointment()
        self.assert_error(self.charge(appointment, RejectingGateway()), 502)
        payment = Payment.objects.get()
        self.assertEqual((payment.status, payment.last_error), (Status.FAILED, "invalid_walletId"))

        gateway = MockAsaasGateway()
        retry = self.charge(appointment, gateway)
        self.assertEqual(retry.status_code, 201, retry.content)
        self.assertEqual(retry.json()["status"], "awaiting_payment")
        self.assertEqual(retry.json()["last_error"], "")
        # Depois de FAILED não há o que procurar: o provedor recusou, nada foi criado.
        self.assertNotIn("find_charge", [name for name, _ in gateway.calls])

    def test_failed_payment_is_revalidated_before_retrying(self):
        appointment = make_appointment()
        self.charge(appointment, RejectingGateway())
        Appointment.objects.filter(pk=appointment.pk).update(status=Appointment.Status.CANCELLED)
        response = self.charge(appointment, MockAsaasGateway())
        self.assert_error(response, 422, "appointment_not_scheduled")

    def test_attempt_in_progress_returns_202_without_calling_gateway(self):
        appointment = make_appointment()
        self.charge(appointment, DownGateway())
        Payment.objects.update(gateway_lease_until=timezone.now() + timedelta(minutes=1))
        gateway = MockAsaasGateway()
        response = self.charge(appointment, gateway)
        self.assertEqual(response.status_code, 202, response.content)
        self.assertEqual(response.json()["status"], "pending_gateway")
        self.assertEqual(gateway.calls, [])

    def test_crashed_attempt_with_expired_lease_is_resumed(self):
        appointment = make_appointment()
        gateway = LostResponseGateway()
        self.charge(appointment, gateway)
        # Simula processo morto no meio: lease vencido, nada gravado do provedor.
        Payment.objects.update(gateway_lease_until=timezone.now() - timedelta(seconds=1))
        response = self.charge(appointment, gateway)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.create_calls(gateway), 1)


class StaleAttemptTests(TestCase):
    def test_superseded_attempt_cannot_overwrite_state(self):
        appointment = make_appointment()
        service = PaymentService(DownGateway())
        with self.assertRaises(PaymentGatewayError):
            service.charge_appointment(appointment.pk, billing_type="PIX")
        payment = Payment.objects.get(appointment=appointment)
        # Uma tentativa antiga (número 0) tentando marcar falha não muda nada.
        service._mark_failed(payment.pk, attempt=0, reason="tarde_demais")
        payment.refresh_from_db()
        self.assertEqual(payment.status, Status.PENDING_GATEWAY)

    def test_second_charge_at_gateway_keeps_first_and_alerts(self):
        appointment = make_appointment()
        payment = (
            PaymentService(MockAsaasGateway())
            .charge_appointment(appointment.pk, billing_type="PIX")
            .payment
        )
        duplicate = mock.Mock(external_id="pay_duplicada", invoice_url="https://i/dup")
        with self.assertLogs("apps.payments.services.payment_service", "ERROR") as logs:
            PaymentService(MockAsaasGateway())._record_success(
                payment.pk, payment.gateway_attempts, duplicate
            )
        self.assertIn("payment_duplicate_at_gateway", logs.output[0])
        self.assertEqual(Payment.objects.get(pk=payment.pk).external_id, payment.external_id)

    def test_customer_created_concurrently_keeps_the_first(self):
        appointment = make_appointment()

        class RacingGateway(MockAsaasGateway):
            def create_customer(self, customer):
                Patient.objects.filter(pk=appointment.patient_id).update(
                    asaas_customer_id="cus_quem_chegou_antes"
                )
                return super().create_customer(customer)

        gateway = RacingGateway()
        PaymentService(gateway).charge_appointment(appointment.pk, billing_type="PIX")
        _, charge = next(call for call in gateway.calls if call[0] == "create_charge")
        self.assertEqual(charge.customer_id, "cus_quem_chegou_antes")


class ReconcileCommandTests(TestCase):
    def setUp(self):
        self.gateway = MockAsaasGateway()
        patcher = mock.patch(
            "apps.payments.management.commands.reconcile_payments.get_gateway",
            return_value=self.gateway,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def stuck_payment(self, *, age=timedelta(minutes=10)):
        appointment = make_appointment()
        with self.assertRaises(PaymentGatewayError):
            PaymentService(DownGateway()).charge_appointment(appointment.pk, billing_type="PIX")
        Payment.objects.filter(appointment=appointment).update(updated_at=timezone.now() - age)
        return Payment.objects.get(appointment=appointment)

    def run_command(self, *args):
        out = StringIO()
        call_command("reconcile_payments", *args, stdout=out)
        return out.getvalue()

    def test_recovers_payment_that_exists_at_gateway(self):
        payment = self.stuck_payment()
        created = self.gateway.create_charge(
            mock.Mock(external_reference=str(payment.appointment_id))
        )
        output = self.run_command()
        payment.refresh_from_db()
        self.assertIn("recovered=1", output)
        self.assertEqual(payment.status, Status.AWAITING_PAYMENT)
        self.assertEqual(payment.external_id, created.external_id)

    def test_marks_failed_when_gateway_has_nothing(self):
        payment = self.stuck_payment()
        output = self.run_command()
        payment.refresh_from_db()
        self.assertIn("failed=1", output)
        self.assertEqual(
            (payment.status, payment.last_error), (Status.FAILED, "not_found_at_gateway")
        )
        # E nunca cria cobrança por conta própria.
        self.assertNotIn("create_charge", [name for name, _ in self.gateway.calls])

    def test_skips_recent_and_leased_payments(self):
        recent = self.stuck_payment(age=timedelta(seconds=5))
        leased = self.stuck_payment()
        Payment.objects.filter(pk=leased.pk).update(
            gateway_lease_until=timezone.now() + timedelta(minutes=1),
            updated_at=timezone.now() - timedelta(minutes=10),
        )
        output = self.run_command("--older-than", "60")
        self.assertIn("skipped=1", output)
        for payment in (recent, leased):
            payment.refresh_from_db()
            self.assertEqual(payment.status, Status.PENDING_GATEWAY)

    def test_gateway_error_keeps_payment_pending(self):
        payment = self.stuck_payment()
        with mock.patch.object(
            self.gateway, "find_charge", side_effect=PaymentGatewayError("x", retryable=True)
        ):
            output = self.run_command()
        payment.refresh_from_db()
        self.assertIn("gateway_error=1", output)
        self.assertEqual(payment.status, Status.PENDING_GATEWAY)
        self.assertIsNone(payment.gateway_lease_until)


class WebhookBeforeResponseTests(TestCase):
    """O webhook pode chegar antes de a resposta do provedor ser gravada."""

    def setUp(self):
        self.appointment = make_appointment()
        with self.assertRaises(PaymentGatewayError):
            PaymentService(LostResponseGateway()).charge_appointment(
                self.appointment.pk, billing_type="PIX"
            )

    def event(self, **payment):
        return {"id": "evt_1", "event": "PAYMENT_RECEIVED", "payment": payment}

    def test_links_event_through_external_reference(self):
        result = handle_webhook_event(
            self.event(id="pay_x", externalReference=str(self.appointment.pk))
        )
        self.assertEqual(result, "applied")
        payment = Payment.objects.get()
        self.assertEqual((payment.status, payment.external_id), (Status.RECEIVED, "pay_x"))

    def test_late_gateway_response_does_not_regress_webhook_status(self):
        handle_webhook_event(self.event(id="pay_x", externalReference=str(self.appointment.pk)))
        payment = Payment.objects.get()
        result = mock.Mock(external_id="pay_x", invoice_url="https://i/x")
        PaymentService(MockAsaasGateway())._record_success(
            payment.pk, payment.gateway_attempts, result
        )
        payment.refresh_from_db()
        self.assertEqual(payment.status, Status.RECEIVED)

    def test_unknown_payment_is_not_marked_as_processed(self):
        result = handle_webhook_event(self.event(id="pay_y", externalReference="nao-e-uuid"))
        self.assertEqual(result, "unknown_payment")
        self.assertFalse(WebhookEvent.objects.exists())  # uma reentrega ainda pode aplicar


class PaymentStatusMigrationTests(TransactionTestCase):
    BEFORE = [("payments", "0001_initial")]
    AFTER = [("payments", "0002_payment_state_machine")]

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_pending_becomes_awaiting_payment_and_back(self):
        payment = (
            PaymentService(MockAsaasGateway())
            .charge_appointment(make_appointment().pk, billing_type="PIX")
            .payment
        )
        Payment.objects.filter(pk=payment.pk).update(status="awaiting_payment")

        old = self.migrate(self.BEFORE).get_model("payments", "Payment")
        self.assertEqual(old.objects.get(pk=payment.pk).status, "pending")
        new = self.migrate(self.AFTER).get_model("payments", "Payment")
        self.assertEqual(new.objects.get(pk=payment.pk).status, "awaiting_payment")

    def test_reverse_refuses_payments_without_counterpart_in_old_schema(self):
        appointment = make_appointment()
        with self.assertRaises(PaymentGatewayError):
            PaymentService(DownGateway()).charge_appointment(appointment.pk, billing_type="PIX")
        with self.assertRaisesMessage(RuntimeError, "reconcile_payments"):
            self.migrate(self.BEFORE)
