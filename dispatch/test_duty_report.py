from datetime import datetime, timedelta
from io import BytesIO
from zoneinfo import ZoneInfo

from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from dispatch.models import Duty, DutyPoint, DutyRole
from users.models import User


class DutyReportTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.viewer = User.objects.create_user(username="viewer", is_staff=True)
        cls.viewer.user_permissions.add(Permission.objects.get(
            content_type__app_label="dispatch", codename="view_duty",
        ))

    def setUp(self):
        self.client.force_login(self.viewer)
        self.url = reverse("admin:dispatch_duty_report")

    def export(self, start_date, end_date):
        response = self.client.post(self.url, {"start_date": start_date, "end_date": end_date})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"],
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertIn(".xlsx", response["Content-Disposition"])
        workbook = load_workbook(BytesIO(response.content), read_only=True)
        self.addCleanup(workbook.close)
        self.assertEqual(len(workbook.worksheets), 1)
        return list(workbook.active.values)

    def add_duty(self, user, role, start, end):
        moscow = ZoneInfo("Europe/Moscow")
        Duty.objects.create(
            user=user, role=role,
            start_datetime=datetime.fromisoformat(start).replace(tzinfo=moscow),
            end_datetime=datetime.fromisoformat(end).replace(tzinfo=moscow),
        )

    def test_form_is_linked_and_defaults_to_previous_calendar_month(self):
        index = self.client.get(reverse("admin:app_list", kwargs={"app_label": "dispatch"}))
        self.assertContains(index, self.url)
        response = self.client.get(self.url)
        last_day = timezone.localdate().replace(day=1) - timedelta(days=1)
        self.assertContains(response, f'value="{last_day.replace(day=1).isoformat()}"')
        self.assertContains(response, f'value="{last_day.isoformat()}"')

    def test_invalid_period_returns_form_errors(self):
        for start, end in [("", "2024-02-29"), ("2024-02-01", "2024-02-30"),
                           ("2024-03-01", "2024-02-29")]:
            with self.subTest(start=start, end=end):
                response = self.client.post(self.url, {"start_date": start, "end_date": end})
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context["form"].errors)

    def test_staff_without_duty_permission_cannot_open_or_download(self):
        self.client.force_login(User.objects.create_user(username="other", is_staff=True))
        self.assertEqual(self.client.get(self.url).status_code, 403)
        response = self.client.post(self.url, {"start_date": "2024-02-01", "end_date": "2024-02-29"})
        self.assertEqual(response.status_code, 403)

    def test_export_counts_distinct_local_days_per_employee_and_system(self):
        primary = DutyRole.objects.create(name="Основная")
        backup = DutyRole.objects.create(name="Резервная")
        standalone = DutyRole.objects.create(name="Без системы")
        DutyPoint.objects.create(name="Связь", level_1_role=primary, level_2_role=backup, level_3_role=primary)
        DutyPoint.objects.create(name="Охрана", level_3_role=primary)
        employee = User.objects.create_user(username="ivan", first_name="Иван Петрович",
                                            last_name="Иванов", is_active=False)
        namesake = User.objects.create_user(username="ivan2", first_name="Иван Петрович", last_name="Иванов")
        other = User.objects.create_user(username="another")
        self.add_duty(employee, primary, "2024-01-30T17:30", "2024-02-03T08:30")
        self.add_duty(employee, backup, "2024-02-02T17:30", "2024-02-04T08:30")
        self.add_duty(employee, primary, "2024-02-29T17:30", "2024-03-03T08:30")
        self.add_duty(namesake, backup, "2024-02-29T09:00", "2024-02-29T18:00")
        self.add_duty(other, backup, "2024-02-15T00:30", "2024-02-16T08:30")
        self.add_duty(other, standalone, "2024-02-20T17:30", "2024-02-21T08:30")
        self.add_duty(other, None, "2024-02-25T17:30", "2024-02-26T08:30")
        self.add_duty(other, primary, "2024-01-28T17:30", "2024-02-01T08:30")
        self.add_duty(other, backup, "2024-03-01T00:30", "2024-03-02T08:30")

        period, headers, *rows = self.export("2024-02-01", "2024-02-29")

        period_text = " ".join(str(cell) for cell in period if cell is not None)
        self.assertRegex(period_text, r"01\.02\.2024|2024-02-01")
        self.assertRegex(period_text, r"29\.02\.2024|2024-02-29")
        self.assertEqual(headers, ("ФИО сотрудника", "Система дежурств", "Количество дежурств (дней)"))
        self.assertCountEqual(rows, [
            ("Иванов Иван Петрович (ivan)", "Связь", 4),
            ("Иванов Иван Петрович (ivan2)", "Связь", 1),
            ("Иванов Иван Петрович (ivan)", "Охрана", 3),
            ("another", "Связь", 1),
            ("another", "Система не назначена", 2),
        ])

    def test_single_day_without_duties_produces_a_readable_empty_report(self):
        period, headers, *rows = self.export("2024-02-29", "2024-02-29")
        self.assertTrue(any(period))
        self.assertIn("ФИО сотрудника", headers)
        self.assertEqual(rows, [])
