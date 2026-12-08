from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase

from apps.appointments.models import Appointment
from apps.core.testing import future, make_appointment


class AppointmentModelTests(TestCase):
    def test_partial_unique_constraint_blocks_double_booking(self):
        appointment = make_appointment()
        with self.assertRaises(IntegrityError), transaction.atomic():
            make_appointment(professional=appointment.professional, date=appointment.date)

    def test_constraint_ignores_cancelled(self):
        date = future()
        cancelled = make_appointment(date=date, status=Appointment.Status.CANCELLED)
        make_appointment(professional=cancelled.professional, date=date)
        self.assertEqual(Appointment.objects.filter(date=date).count(), 2)

    def test_professional_and_patient_are_protected(self):
        appointment = make_appointment()
        for related in [appointment.professional, appointment.patient]:
            with self.subTest(model=type(related).__name__), self.assertRaises(ProtectedError):
                related.delete()

    def test_str(self):
        appointment = make_appointment()
        self.assertIn(appointment.professional.social_name, str(appointment))
        self.assertIn(appointment.professional.social_name, str(appointment.professional))
        self.assertEqual(str(appointment.patient), appointment.patient.social_name)
