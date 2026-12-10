"""BOLA/IDOR em profissionais: diretório público entre autenticados, escrita só do dono."""

from apps.core.testing import AccessControlTestCase, make_appointment, make_user

URL = "/api/v1/professionals/"


def detail(professional) -> str:
    return f"{URL}{professional.pk}/"


class ProfessionalDirectoryTests(AccessControlTestCase):
    def test_any_authenticated_user_reads_directory_without_private_fields(self):
        self.login(self.pat_a_user)
        rows = self.client.get(URL).json()["results"]
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertNotIn("asaas_wallet_id", row)
            self.assertNotIn("user", row)

    def test_owner_and_admin_see_private_fields(self):
        self.login(self.prof_a_user)
        own = self.client.get(detail(self.prof_a)).json()
        other = self.client.get(detail(self.prof_b)).json()
        self.assertEqual(own["asaas_wallet_id"], self.prof_a.asaas_wallet_id)
        self.assertNotIn("asaas_wallet_id", other)

        self.login(self.admin)
        self.assertIn("asaas_wallet_id", self.client.get(detail(self.prof_b)).json())


class ProfessionalWriteTests(AccessControlTestCase):
    def setUp(self):
        super().setUp()
        self.login(self.prof_a_user)

    def full_payload(self, **overrides) -> dict:
        data = {
            "social_name": "Invadido",
            "profession": "Psicologia",
            "address": "Rua X, 1",
            "contact": "invasor@lacrei.test",
        }
        data.update(overrides)
        return data

    def test_cannot_update_another_professional(self):
        # O diretório é visível, então a tentativa responde 403 (não 404).
        self.assert_denied(
            self.client.put(detail(self.prof_b), self.full_payload(), format="json"), 403
        )
        self.assert_denied(
            self.client.patch(detail(self.prof_b), {"asaas_wallet_id": "wal-hack"}, format="json"),
            403,
        )
        self.prof_b.refresh_from_db()
        self.assertNotEqual(self.prof_b.asaas_wallet_id, "wal-hack")

    def test_cannot_delete_another_professional_or_self(self):
        self.assert_denied(self.client.delete(detail(self.prof_b)), 403)
        self.assert_denied(self.client.delete(detail(self.prof_a)), 403)

    def test_can_update_own_record(self):
        response = self.client.patch(
            detail(self.prof_a), {"asaas_wallet_id": "wal-nova"}, format="json"
        )
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["asaas_wallet_id"], "wal-nova")

    def test_cannot_relink_own_account(self):
        response = self.client.patch(detail(self.prof_a), {"user": make_user().pk}, format="json")
        self.assert_denied(response, 403)

    def test_cannot_create_professionals(self):
        self.login(self.pat_a_user)
        self.assert_denied(self.client.post(URL, self.full_payload(), format="json"), 403)


class ProfessionalAppointmentsActionTests(AccessControlTestCase):
    """/professionals/{id}/appointments/ respeita o escopo de consultas."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        # pat_b também tem consulta com prof_a: pat_a não pode vê-la pela agenda do prof_a.
        cls.appt_a_with_b = make_appointment(professional=cls.prof_a, patient=cls.pat_b)

    def ids(self, professional) -> set[str]:
        response = self.client.get(f"{detail(professional)}appointments/")
        self.assertEqual(response.status_code, 200)
        return {row["id"] for row in response.json()["results"]}

    def test_professional_sees_whole_own_agenda(self):
        self.login(self.prof_a_user)
        self.assertEqual(self.ids(self.prof_a), {str(self.appt_a.pk), str(self.appt_a_with_b.pk)})

    def test_professional_sees_nothing_in_another_agenda(self):
        self.login(self.prof_b_user)
        self.assertEqual(self.ids(self.prof_a), set())  # nem a consulta do paciente dele (pat_b)
        self.login(self.prof_a_user)
        self.assertEqual(self.ids(self.prof_b), set())

    def test_patient_sees_only_own_appointments_in_agenda(self):
        self.login(self.pat_a_user)
        self.assertEqual(self.ids(self.prof_a), {str(self.appt_a.pk)})
