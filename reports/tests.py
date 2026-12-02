"""Report generation tests."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from openpyxl import load_workbook
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from accounts.models import User
from monitoring.models import StatusChoices, WaterProduction, WaterQuality
from solar.models import SolarSystem
from .utils import gather_report_data, generate_pdf, generate_excel


class ReportUtilsTest(TestCase):
    def test_gather_uses_production_records_in_selected_period(self):
        WaterProduction.objects.create(
            date=date(2026, 10, 1), daily_production_liters='510.30',
        )
        WaterProduction.objects.create(
            date=date(2026, 10, 18), daily_production_liters='600.00',
        )
        WaterQuality.objects.create(
            ph='5.80', tds='550.00', turbidity='6.00', temperature='24.00',
            flow_rate='2.00', water_pressure='1.00', water_level='40.00',
            status=StatusChoices.CRITICAL,
            recorded_at=timezone.make_aware(datetime(2026, 10, 1, 12)),
        )

        data = gather_report_data(date(2026, 10, 1), date(2026, 10, 17))

        self.assertEqual(data['production']['total_liters'], Decimal('510.30'))
        self.assertEqual(data['production']['avg_daily'], Decimal('510.30'))
        self.assertEqual(data['production']['days'], 1)
        self.assertEqual(len(data['production']['records']), 1)
        self.assertEqual(data['water_quality']['count'], 1)
        self.assertEqual(data['water_quality']['critical'], 1)

    def test_exports_include_all_sensor_rows_within_selected_dates(self):
        report_date = date(2026, 10, 1)
        first_reading_at = timezone.make_aware(datetime(2026, 10, 1))
        WaterQuality.objects.bulk_create([
            WaterQuality(
                ph='7.00',
                tds='120.00',
                turbidity='0.50',
                temperature='25.00',
                flow_rate='10.00',
                water_pressure='2.50',
                water_level='70.00',
                recorded_at=first_reading_at + timedelta(minutes=index),
            )
            for index in range(101)
        ])
        WaterQuality.objects.create(
            ph='7.00',
            tds='120.00',
            turbidity='0.50',
            temperature='25.00',
            flow_rate='10.00',
            water_pressure='2.50',
            water_level='70.00',
            recorded_at=first_reading_at + timedelta(days=1),
        )
        SolarSystem.objects.create(
            panel_voltage='24.00',
            panel_current='5.00',
            power_output='120.00',
            recorded_at=first_reading_at,
        )
        SolarSystem.objects.create(
            panel_voltage='24.00',
            panel_current='5.00',
            power_output='120.00',
            recorded_at=first_reading_at + timedelta(days=1),
        )

        data = gather_report_data(report_date, report_date)

        self.assertEqual(data['water_quality']['count'], 101)
        self.assertEqual(len(data['water_quality']['records']), 101)
        self.assertEqual(data['solar']['readings'], 1)
        self.assertEqual(
            {timezone.localtime(record.recorded_at).date() for record in data['solar']['records']},
            {report_date},
        )
        pdf = generate_pdf(data, 'Selected Date Range')
        self.assertTrue(pdf.startswith(b'%PDF'))

        workbook = load_workbook(BytesIO(generate_excel(data, 'Selected Date Range')))
        try:
            self.assertEqual(workbook['Water Quality'].max_row, 102)
            self.assertEqual(workbook['Solar'].max_row, 2)
        finally:
            workbook.close()

    def test_gather_and_pdf(self):
        today = date.today()
        data = gather_report_data(today, today)
        pdf = generate_pdf(data, 'Test Report')
        self.assertTrue(len(pdf) > 100)
        self.assertTrue(pdf[:4] == b'%PDF')

    def test_excel_generation(self):
        today = date.today()
        data = gather_report_data(today, today)
        xlsx = generate_excel(data, 'Test Report')
        self.assertTrue(len(xlsx) > 100)


class ReportViewsTest(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='repuser', password='pass12345', role=User.Role.ADMIN,
        )
        self.client.login(username='repuser', password='pass12345')

    def test_report_list(self):
        response = self.client.get(reverse('reports:report_list'))
        self.assertEqual(response.status_code, 200)

    def test_generate_page(self):
        response = self.client.get(reverse('reports:report_generate'))
        self.assertEqual(response.status_code, 200)
