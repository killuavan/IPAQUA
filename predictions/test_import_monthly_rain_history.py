import json
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from predictions.models import MonthlyRainPrediction


class ImportMonthlyRainHistoryTests(TestCase):
    def setUp(self):
        self.record = {
            'created_at': '2026-07-23T04:29:54.433963+00:00',
            'year': 2026,
            'month': 7,
            'location_name': 'Metro Manila, Philippines',
            'latitude': 14.5995,
            'longitude': 120.9842,
            'climate_normal_mm': 350.0,
            'predicted_total_mm': 345.9,
            'predicted_rainy_days': 26,
            'rain_level': 'WET',
            'will_be_rainy_month': True,
            'spring_dirt_probability_pct': 96.0,
            'spring_dirt_risk_level': 'CRITICAL',
            'predicted_dirty_spring': True,
            'dirt_reasons': ['Heavy rain expected.'],
            'method': 'hybrid_ml_monthly',
            'summary': 'July 2026: WET.',
            'recommendations': ['Monitor turbidity after rain events.'],
        }
        self.temp_dir = TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.json_path = Path(self.temp_dir.name) / 'predictions.json'

    def write_json(self, records):
        self.json_path.write_text(json.dumps(records), encoding='utf-8')

    def test_import_is_idempotent_and_does_not_assign_user(self):
        self.write_json([self.record])

        call_command(
            'import_monthly_rain_history',
            json_path=str(self.json_path),
            stdout=None,
        )
        call_command(
            'import_monthly_rain_history',
            json_path=str(self.json_path),
            stdout=None,
        )

        self.assertEqual(MonthlyRainPrediction.objects.count(), 1)
        prediction = MonthlyRainPrediction.objects.get()
        self.assertIsNone(prediction.created_by)
        self.assertEqual(prediction.month, 7)
        self.assertEqual(prediction.predicted_total_mm, 345.9)
        self.assertEqual(
            prediction.created_at,
            datetime(2026, 7, 23, 4, 29, 54, 433963, tzinfo=timezone.utc),
        )

    def test_rejects_user_identifiers_and_makes_no_partial_import(self):
        valid = dict(self.record)
        with_identifier = dict(self.record, created_by_id=1)
        self.write_json([valid, with_identifier])

        with self.assertRaisesMessage(CommandError, 'unexpected fields: created_by_id'):
            call_command(
                'import_monthly_rain_history',
                json_path=str(self.json_path),
                stdout=None,
            )

        self.assertEqual(MonthlyRainPrediction.objects.count(), 0)
