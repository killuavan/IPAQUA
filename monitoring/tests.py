"""Tests for monitoring models and views."""
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from django.core.management import call_command
from django.core.management.base import CommandError

from accounts.models import User
from notifications.models import Notification
from solar.models import Battery, PowerStatus
from .models import (
    MonitoringThreshold, StatusChoices, WarningLevel,
    WaterProduction, WaterQuality, WaterTank,
)


class WaterQualityModelTest(TestCase):
    def reading(self, **overrides):
        values = {
            'ph': Decimal('7.2'),
            'tds': Decimal('150'),
            'turbidity': Decimal('0.5'),
            'temperature': Decimal('25'),
            'flow_rate': Decimal('10'),
            'water_pressure': Decimal('2.5'),
            'water_level': Decimal('70'),
        }
        values.update(overrides)
        return WaterQuality(**values)

    def test_normal_classification(self):
        wq = WaterQuality(
            ph=Decimal('7.2'),
            tds=Decimal('150'),
            turbidity=Decimal('0.5'),
            temperature=Decimal('25'),
            flow_rate=Decimal('10'),
            water_pressure=Decimal('2.5'),
            water_level=Decimal('70'),
        )
        self.assertEqual(wq.classify_status(), StatusChoices.NORMAL)

    def test_critical_classification(self):
        wq = WaterQuality(
            ph=Decimal('4.0'),
            tds=Decimal('800'),
            turbidity=Decimal('10'),
            temperature=Decimal('45'),
            flow_rate=Decimal('1'),
            water_pressure=Decimal('0.3'),
            water_level=Decimal('20'),
        )
        self.assertEqual(wq.classify_status(), StatusChoices.CRITICAL)

    def test_save_sets_status(self):
        wq = WaterQuality.objects.create(
            ph=Decimal('7.0'),
            tds=Decimal('100'),
            turbidity=Decimal('0.3'),
            temperature=Decimal('24'),
            flow_rate=Decimal('12'),
            water_pressure=Decimal('3.0'),
            water_level=Decimal('80'),
        )
        self.assertEqual(wq.status, StatusChoices.NORMAL)

    def test_three_stage_warning_levels(self):
        self.assertEqual(
            self.reading(turbidity=Decimal('2')).classify_warning_level(),
            WarningLevel.FIRST,
        )
        self.assertEqual(
            self.reading(turbidity=Decimal('4')).classify_warning_level(),
            WarningLevel.MIDDLE,
        )
        self.assertEqual(
            self.reading(turbidity=Decimal('6')).classify_warning_level(),
            WarningLevel.DANGER,
        )

    def test_editable_threshold_changes_classification(self):
        MonitoringThreshold.objects.create(
            tds_normal_max=100,
            tds_danger_max=200,
        )
        self.assertEqual(
            self.reading(tds=Decimal('150')).classify_warning_level(),
            WarningLevel.FIRST,
        )

    def test_demo_readings_are_labeled_and_idempotent(self):
        options = {
            'start': date(2026, 9, 22),
            'end': date(2026, 9, 22),
            'interval_minutes': 10,
        }
        call_command('seed_demo_water_quality', **options)
        first_run_times = list(
            WaterQuality.objects.order_by('recorded_at').values_list('recorded_at', flat=True)
        )
        first_run_values = list(
            WaterQuality.objects.order_by('recorded_at').values_list(
                'ph', 'tds', 'turbidity', 'flow_rate', 'water_pressure', 'water_level',
            )
        )
        call_command('seed_demo_water_quality', **options)

        records = WaterQuality.objects.all()
        self.assertEqual(records.count(), 144)
        self.assertTrue(all('[SIMULATED DEMO' in row.notes for row in records))
        self.assertEqual(
            records.filter(recorded_at__date='2026-09-22').count(),
            144,
        )
        self.assertTrue(any(timestamp.second > 0 for timestamp in first_run_times))
        self.assertTrue(any(
            (later - earlier).total_seconds() != 600
            for earlier, later in zip(first_run_times, first_run_times[1:])
        ))
        self.assertEqual(
            list(WaterQuality.objects.order_by('recorded_at').values_list('recorded_at', flat=True)),
            first_run_times,
        )
        self.assertEqual(
            list(WaterQuality.objects.order_by('recorded_at').values_list(
                'ph', 'tds', 'turbidity', 'flow_rate', 'water_pressure', 'water_level',
            )),
            first_run_values,
        )
        max_changes = (Decimal('0.05'), Decimal('1.50'), Decimal('0.03'),
                       Decimal('0.30'), Decimal('0.05'), Decimal('0.30'))
        ordered_values = list(records.order_by('recorded_at').values_list(
            'ph', 'tds', 'turbidity', 'flow_rate', 'water_pressure', 'water_level',
        ))
        for previous, current in zip(ordered_values, ordered_values[1:]):
            for before, after, limit in zip(previous, current, max_changes):
                self.assertLessEqual(abs(after - before), limit)


class WaterTankModelTest(TestCase):
    def test_empty_status(self):
        tank = WaterTank.objects.create(
            name='Test Tank',
            capacity_liters=1000,
            current_level_percent=3,
        )
        self.assertEqual(tank.status, 'EMPTY')

    def test_volume_calculation(self):
        tank = WaterTank.objects.create(
            name='Calc Tank',
            capacity_liters=1000,
            current_level_percent=50,
        )
        self.assertEqual(float(tank.current_volume_liters), 500.0)


class WaterProductionModelTest(TestCase):
    def test_target_defaults_to_80_liters(self):
        self.assertEqual(WaterProduction().target_liters, Decimal('80'))

    def test_seeded_production_uses_full_40_liter_drums(self):
        recorder = User.objects.create_user(
            username='KILLUA',
            first_name='Killua Van Archer',
            last_name='Ong',
            role=User.Role.OPERATOR,
        )
        call_command('seed_data', stdout=StringIO())
        records = WaterProduction.objects.all()

        self.assertEqual(records.count(), 14)
        for record in records:
            self.assertEqual(record.target_liters, Decimal('80'))
            self.assertEqual(record.recorded_by, recorder)
            self.assertEqual(str(record.recorded_by), 'Killua Van Archer Ong (Operator)')
            self.assertEqual(record.daily_production_liters % Decimal('40'), Decimal('0'))
            self.assertGreaterEqual(record.daily_production_liters, Decimal('40'))
            self.assertLessEqual(record.daily_production_liters, Decimal('160'))
        drum = WaterTank.objects.get(name='Production Drum')
        self.assertEqual(drum.capacity_liters, Decimal('40'))

    def test_seed_data_fills_missing_days_and_updates_synthetic_targets(self):
        recorder = User.objects.create_user(
            username='KILLUA',
            first_name='Killua Van Archer',
            last_name='Ong',
            role=User.Role.OPERATOR,
        )
        today = timezone.now().date()
        start = today - timedelta(days=5)
        WaterProduction.objects.create(
            date=start,
            daily_production_liters=Decimal('80'),
            target_liters=Decimal('100'),
            notes='Synthetic demo production: 2 full drums x 40 L; target 100 L.',
        )
        WaterProduction.objects.create(
            date=today,
            daily_production_liters=Decimal('120'),
            target_liters=Decimal('100'),
            notes='Synthetic demo production: 3 full drums x 40 L; target 100 L.',
        )

        call_command('seed_data', stdout=StringIO())

        records = WaterProduction.objects.filter(date__range=(start, today)).order_by('date')
        self.assertEqual(records.count(), 6)
        self.assertEqual(
            list(records.values_list('date', flat=True)),
            [start + timedelta(days=offset) for offset in range(6)],
        )
        self.assertTrue(all(record.target_liters == Decimal('80') for record in records))
        self.assertTrue(all(record.recorded_by == recorder for record in records))
        self.assertTrue(all(
            record.daily_production_liters % Decimal('40') == Decimal('0')
            for record in records
        ))

    def test_import_production_history_assigns_operator_and_is_idempotent(self):
        operator = User.objects.create_user(
            username='production-operator',
            role=User.Role.OPERATOR,
        )
        existing = WaterProduction.objects.create(
            date=date(2026, 12, 1),
            daily_production_liters=Decimal('80'),
            target_liters=Decimal('80'),
            notes='Existing production record.',
        )
        rows = [
            {
                'date': '2026-12-01',
                'daily_production_liters': '120.00',
                'target_liters': '80.00',
                'recorded_by_role': 'OPERATOR',
                'notes': 'Synthetic production data.',
            },
            {
                'date': '2026-12-02',
                'daily_production_liters': '40.00',
                'target_liters': '80.00',
                'recorded_by_role': 'OPERATOR',
                'notes': 'Synthetic production data.',
            },
        ]

        with TemporaryDirectory() as temp_dir:
            csv_path = Path(temp_dir) / 'production.csv'
            with csv_path.open('w', newline='', encoding='utf-8') as output:
                writer = csv.DictWriter(output, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)

            first_output = StringIO()
            call_command(
                'import_production_history',
                csv_path=str(csv_path),
                recorded_by=operator.username,
                stdout=first_output,
            )
            call_command(
                'import_production_history',
                csv_path=str(csv_path),
                recorded_by=operator.username,
                stdout=StringIO(),
            )

        existing.refresh_from_db()
        imported = WaterProduction.objects.get(date=date(2026, 12, 2))
        self.assertIn('Imported 1 production records; skipped 1 dates', first_output.getvalue())
        self.assertEqual(existing.daily_production_liters, Decimal('80'))
        self.assertIsNone(existing.recorded_by_id)
        self.assertEqual(imported.recorded_by, operator)
        self.assertEqual(imported.daily_production_liters, Decimal('40'))
        self.assertEqual(WaterProduction.objects.count(), 2)

    def test_import_production_history_rejects_non_operator(self):
        admin = User.objects.create_user(
            username='production-admin',
            role=User.Role.ADMIN,
            is_staff=True,
        )
        with TemporaryDirectory() as temp_dir:
            csv_path = Path(temp_dir) / 'production.csv'
            csv_path.write_text('', encoding='utf-8')
            with self.assertRaisesMessage(CommandError, 'active Operator'):
                call_command(
                    'import_production_history',
                    recorded_by=admin.username,
                    csv_path=str(csv_path),
                    stdout=StringIO(),
                )


class MonitoringViewsTest(TestCase):
    def setUp(self):
        self.client = Client()
        self.user = User.objects.create_user(
            username='monuser', password='pass12345', role=User.Role.OPERATOR,
        )
        self.client.login(username='monuser', password='pass12345')

    def test_water_quality_list(self):
        response = self.client.get(reverse('monitoring:water_quality_list'))
        self.assertEqual(response.status_code, 200)

    @patch('monitoring.views.timezone.now')
    def test_water_quality_list_hides_future_readings_without_demo_label(self, mock_now):
        current_time = timezone.make_aware(datetime(2026, 10, 4, 12, 0))
        mock_now.return_value = current_time
        reading_fields = {
            'ph': Decimal('7.2'),
            'tds': Decimal('150'),
            'turbidity': Decimal('0.5'),
            'temperature': Decimal('25'),
            'flow_rate': Decimal('10'),
            'water_pressure': Decimal('2.5'),
            'water_level': Decimal('70'),
            'notes': '[SIMULATED DEMO - NOT A POTABILITY TEST]',
        }
        available = WaterQuality.objects.create(
            recorded_at=current_time - timedelta(minutes=10), **reading_fields,
        )
        future = WaterQuality.objects.create(
            recorded_at=current_time + timedelta(days=1), **reading_fields,
        )

        response = self.client.get(reverse('monitoring:water_quality_list'))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context['page_obj'].object_list), [available])
        self.assertNotContains(response, 'SIMULATED')
        self.assertNotIn(future, response.context['page_obj'].object_list)

        detail_response = self.client.get(
            reverse('monitoring:water_quality_detail', args=[available.pk]),
        )
        self.assertNotContains(detail_response, 'SIMULATED')

    def test_create_water_quality(self):
        response = self.client.post(reverse('monitoring:water_quality_create'), {
            'ph': '7.1',
            'tds': '120',
            'turbidity': '0.4',
            'temperature': '26',
            'flow_rate': '15',
            'water_pressure': '2.8',
            'water_level': '75',
            'notes': 'Test reading',
            'recorded_at': timezone.now().strftime('%Y-%m-%dT%H:%M'),
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(WaterQuality.objects.count(), 1)

    def test_production_list(self):
        WaterProduction.objects.create(
            date=timezone.now().date(),
            daily_production_liters=400,
            target_liters=500,
        )
        response = self.client.get(reverse('monitoring:production_list'))
        self.assertEqual(response.status_code, 200)

    def test_pump_list_hides_page_title(self):
        pump_list_url = reverse('monitoring:pump_list')
        response = self.client.get(pump_list_url)

        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, '<h1 class="page-title">', html=True)
        self.assertNotContains(response, 'Pump & UV Monitoring')
        self.assertNotContains(response, f'href="{pump_list_url}"')

    @patch('iot.firebase_client.write_path')
    def test_operator_can_save_thresholds_and_sync_firebase(self, write_path):
        response = self.client.post(reverse('monitoring:threshold_settings'), {
            'ph_normal_min': '6.5',
            'ph_normal_max': '8.5',
            'ph_danger_min': '6.0',
            'ph_danger_max': '9.0',
            'tds_normal_max': '250',
            'tds_danger_max': '500',
            'turbidity_normal_max': '1',
            'turbidity_danger_max': '5',
            'battery_warning_percent': '30',
            'battery_critical_percent': '15',
            'battery_empty_voltage': '11.8',
            'battery_full_voltage': '12.7',
            'device_offline_seconds': '60',
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(MonitoringThreshold.objects.get().tds_normal_max, 250)
        write_path.assert_called_once()

    @patch('monitoring.views.messages.warning')
    @patch(
        'iot.firebase_client.write_path',
        side_effect=RuntimeError('Firebase is not configured'),
    )
    def test_threshold_sync_failure_is_logged_not_shown(
        self, write_path, warning_message,
    ):
        with self.assertLogs('monitoring.views', level='WARNING') as logs:
            response = self.client.post(
                reverse('monitoring:threshold_settings'),
                {
                    'ph_normal_min': '6.5',
                    'ph_normal_max': '8.5',
                    'ph_danger_min': '6.0',
                    'ph_danger_max': '9.0',
                    'tds_normal_max': '250',
                    'tds_danger_max': '500',
                    'turbidity_normal_max': '1',
                    'turbidity_danger_max': '5',
                    'battery_warning_percent': '30',
                    'battery_critical_percent': '15',
                    'battery_empty_voltage': '11.8',
                    'battery_full_voltage': '12.7',
                    'device_offline_seconds': '60',
                },
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(MonitoringThreshold.objects.get().tds_normal_max, 250)
        self.assertIn('Firebase is not configured', logs.output[0])
        warning_message.assert_not_called()
        write_path.assert_called_once()

    @patch('monitoring.views._sync_thresholds_from_firebase', return_value=None)
    @patch('iot.firebase_client.write_path')
    def test_lowering_threshold_alerts_on_latest_reading(self, write_path, _sync):
        reading = WaterQuality.objects.create(
            ph=Decimal('7.2'),
            tds=Decimal('150'),
            turbidity=Decimal('0.8'),
            temperature=Decimal('25'),
            flow_rate=Decimal('10'),
            water_pressure=Decimal('2.5'),
            water_level=Decimal('70'),
        )
        self.assertEqual(reading.warning_level, WarningLevel.NORMAL)

        response = self.client.post(reverse('monitoring:threshold_settings'), {
            'ph_normal_min': '6.5',
            'ph_normal_max': '8.5',
            'ph_danger_min': '6.0',
            'ph_danger_max': '9.0',
            'tds_normal_max': '250',
            'tds_danger_max': '500',
            'turbidity_normal_max': '0.5',
            'turbidity_danger_max': '5',
            'battery_warning_percent': '30',
            'battery_critical_percent': '15',
            'battery_empty_voltage': '11.8',
            'battery_full_voltage': '12.7',
            'device_offline_seconds': '60',
        })

        self.assertEqual(response.status_code, 302)
        reading.refresh_from_db()
        self.assertEqual(reading.warning_level, WarningLevel.FIRST)
        alert = Notification.objects.get(alert_type='WATER_QUALITY')
        self.assertEqual(alert.severity, 'WARNING')
        self.assertIn('Turbidity=0.80', alert.message)
        write_path.assert_called_once()

    @patch('monitoring.views._sync_thresholds_from_firebase', return_value=None)
    @patch('iot.firebase_client.write_path')
    def test_battery_threshold_change_creates_critical_alert(self, write_path, _sync):
        battery = Battery.objects.create(
            name='Main Battery Bank',
            voltage=Decimal('12.0'),
            percentage=Decimal('20'),
        )
        self.assertEqual(battery.status, PowerStatus.WARNING)

        response = self.client.post(reverse('monitoring:threshold_settings'), {
            'ph_normal_min': '6.5',
            'ph_normal_max': '8.5',
            'ph_danger_min': '6.0',
            'ph_danger_max': '9.0',
            'tds_normal_max': '250',
            'tds_danger_max': '500',
            'turbidity_normal_max': '1',
            'turbidity_danger_max': '5',
            'battery_warning_percent': '40',
            'battery_critical_percent': '25',
            'battery_empty_voltage': '11.8',
            'battery_full_voltage': '12.7',
            'device_offline_seconds': '60',
        })

        self.assertEqual(response.status_code, 302)
        battery.refresh_from_db()
        self.assertEqual(battery.status, PowerStatus.CRITICAL)
        alert = Notification.objects.get(alert_type='BATTERY')
        self.assertEqual(alert.severity, 'CRITICAL')
        self.assertIn('Main Battery Bank', alert.message)
        write_path.assert_called_once()

    @patch('monitoring.views._sync_thresholds_from_firebase', return_value=None)
    @patch('iot.firebase_client.write_path')
    def test_threshold_save_alerts_existing_critical_battery_without_duplicate(
        self, write_path, _sync,
    ):
        battery = Battery.objects.create(
            name='Main Battery Bank',
            voltage=Decimal('12.0'),
            percentage=Decimal('0'),
        )
        self.assertEqual(battery.status, PowerStatus.CRITICAL)
        form_data = {
            'ph_normal_min': '6.5',
            'ph_normal_max': '8.5',
            'ph_danger_min': '6.0',
            'ph_danger_max': '9.0',
            'tds_normal_max': '250',
            'tds_danger_max': '500',
            'turbidity_normal_max': '1',
            'turbidity_danger_max': '5',
            'battery_warning_percent': '40',
            'battery_critical_percent': '25',
            'battery_empty_voltage': '11.8',
            'battery_full_voltage': '12.7',
            'device_offline_seconds': '60',
        }

        for _ in range(2):
            response = self.client.post(
                reverse('monitoring:threshold_settings'), form_data,
            )
            self.assertEqual(response.status_code, 302)

        alert = Notification.objects.get(alert_type='BATTERY')
        self.assertEqual(alert.severity, 'CRITICAL')
        self.assertEqual(Notification.objects.filter(alert_type='BATTERY').count(), 1)
        write_path.assert_called()
