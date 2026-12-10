"""BOLA/IDOR em pacientes: cada perfil só lê e altera o que lhe pertence."""

from apps.core.testing import AccessControlTestCase, make_user, valid_cpf

URL = "/api/v1/patients/"


def detail(patient) -> str:
    return f"{URL}{patient.pk}/"


class PatientAsPatientTests(AccessControlTestCase):
    def setUp(self):
        super().setUp()
        self.login(self.pat_a_user)

    def test_list_contains_only_self(self):
        response = self.client.get(URL)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([row["id"] for row in response.json()["results"]], [str(self.pat_a.pk)])

    def test_reads_own_record_with_masked_cpf(self):
        body = self.client.get(detail(self.pat_a)).json()
        self.assertEqual(body["email"], self.pat_a.email)
        self.assertEqual(body["cpf_masked"], self.pat_a.cpf_masked)
        self.assertNotIn("cpf", body)

    def test_cannot_read_other_patient(self):
        self.assert_denied(self.client.get(detail(self.pat_b)), 404)

    def test_cannot_update_other_patient(self):
        payload = {"social_name": "Invadido", "email": "x@lacrei.test", "cpf": valid_cpf()}
        self.assert_denied(self.client.put(detail(self.pat_b), payload, format="json"), 404)
        self.assert_denied(
            self.client.patch(detail(self.pat_b), {"social_name": "Invadido"}, format="json"), 404
        )
        self.pat_b.refresh_from_db()
        self.assertNotEqual(self.pat_b.social_name, "Invadido")

    def test_cannot_delete_any_patient_and_learns_nothing(self):
        # Excluir é ação de admin: 403 antes de buscar o registro, para qualquer ID,
        # inclusive inexistente. A resposta não depende de o registro existir.
        self.assert_denied(self.client.delete(detail(self.pat_b)), 403)
        self.assert_denied(self.client.delete(f"{URL}00000000-0000-0000-0000-000000000000/"), 403)

    def test_can_update_self(self):
        response = self.client.patch(detail(self.pat_a), {"social_name": "Alex S."}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(response.json()["social_name"], "Alex S.")

    def test_cannot_delete_self(self):
        self.assert_denied(self.client.delete(detail(self.pat_a)), 403)

    def test_cannot_create_patients(self):
        payload = {"social_name": "Novo", "email": "novo@lacrei.test", "cpf": valid_cpf()}
        self.assert_denied(self.client.post(URL, payload, format="json"), 403)

    def test_cannot_relink_own_account(self):
        other = make_user()
        response = self.client.patch(detail(self.pat_a), {"user": other.pk}, format="json")
        self.assert_denied(response, 403)
        self.pat_a.refresh_from_db()
        self.assertEqual(self.pat_a.user_id, self.pat_a_user.pk)


class PatientAsProfessionalTests(AccessControlTestCase):
    def setUp(self):
        super().setUp()
        self.login(self.prof_a_user)

    def test_lists_only_own_patients_with_minimal_data(self):
        rows = self.client.get(URL).json()["results"]
        self.assertEqual(rows, [{"id": str(self.pat_a.pk), "social_name": self.pat_a.social_name}])

    def test_reads_own_patient_without_email_or_cpf(self):
        body = self.client.get(detail(self.pat_a)).json()
        self.assertEqual(set(body), {"id", "social_name"})

    def test_cannot_read_patient_of_another_professional(self):
        self.assert_denied(self.client.get(detail(self.pat_b)), 404)

    def test_cannot_edit_or_delete_own_patient(self):
        # Visível (atende o paciente), mas o cadastro é do paciente: 403, não 404.
        response = self.client.patch(detail(self.pat_a), {"social_name": "X"}, format="json")
        self.assert_denied(response, 403)
        self.assert_denied(self.client.delete(detail(self.pat_a)), 403)

    def test_cannot_touch_patient_of_another_professional(self):
        self.assert_denied(
            self.client.patch(detail(self.pat_b), {"social_name": "X"}, format="json"), 404
        )
        self.assert_denied(self.client.delete(detail(self.pat_b)), 403)  # ação de admin


class PatientWithoutProfileTests(AccessControlTestCase):
    def setUp(self):
        super().setUp()
        self.login(self.outsider)

    def test_sees_nothing(self):
        self.assertEqual(self.client.get(URL).json()["count"], 0)
        self.assert_denied(self.client.get(detail(self.pat_a)), 404)


class PatientAsAdminTests(AccessControlTestCase):
    def test_sees_everyone_and_can_link_account(self):
        self.assertEqual(self.client.get(URL).json()["count"], 2)
        account = make_user()
        response = self.client.post(
            URL,
            {
                "social_name": "Novo",
                "email": "novo@lacrei.test",
                "cpf": valid_cpf(),
                "user": account.pk,
            },
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()["user"], account.pk)

    def test_account_cannot_be_linked_to_two_patients(self):
        response = self.client.patch(
            detail(self.pat_b), {"user": self.pat_a_user.pk}, format="json"
        )
        error = self.assert_error(response, 400, "validation_error")
        self.assertIn("user", error["details"])
