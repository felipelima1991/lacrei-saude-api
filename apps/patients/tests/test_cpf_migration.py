"""As 3 migrations do CPF, de ponta a ponta e de volta, com dados reais no PostgreSQL."""

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

from apps.core.crypto import blind_index, decrypt

BEFORE = [("patients", "0002_user_profile_link")]
AFTER = [("patients", "0005_cpf_protection_contract")]
CPFS = ["52998224725", "11144477735"]


class CpfMigrationTests(TransactionTestCase):
    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def tearDown(self):
        self.migrate(executor_leaf_nodes())

    def test_forward_encrypts_and_backward_restores(self):
        old_apps = self.migrate(BEFORE)
        Patient = old_apps.get_model("patients", "Patient")
        for i, cpf in enumerate(CPFS):
            Patient.objects.create(social_name=f"P{i}", cpf=cpf, email=f"p{i}@lacrei.test")

        new_apps = self.migrate(AFTER)
        rows = list(new_apps.get_model("patients", "Patient").objects.order_by("social_name"))
        self.assertEqual([decrypt(r.cpf_encrypted) for r in rows], CPFS)
        self.assertEqual(
            [r.cpf_hash for r in rows], [blind_index(c, purpose="patient.cpf") for c in CPFS]
        )
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_name = 'patients_patient'"
            )
            columns = {row[0] for row in cursor.fetchall()}
            cursor.execute("SELECT cpf_encrypted FROM patients_patient")
            stored = " ".join(row[0] for row in cursor.fetchall())
        self.assertNotIn("cpf", columns)  # a coluna em texto puro não existe mais
        for cpf in CPFS:
            self.assertNotIn(cpf, stored)

        restored = self.migrate(BEFORE).get_model("patients", "Patient")
        self.assertEqual(sorted(restored.objects.values_list("cpf", flat=True)), sorted(CPFS))


def executor_leaf_nodes():
    executor = MigrationExecutor(connection)
    executor.loader.build_graph()
    return executor.loader.graph.leaf_nodes()
