from datetime import timedelta
from unittest.mock import patch

from django.test import TestCase, override_settings
from django.utils import timezone

from predictions.models import MonthlyRainPrediction
from predictions.services import ensure_auto_monthly_prediction, run_monthly_rain_prediction


TARGET = {
    'year': 2027,
    'month': 1,
    'month_label': 'January 2027',
    'current_year': 2026,
    'current_month': 12,
    'current_month_label': 'December 2026',
}


class MonthlyPredictionIdempotencyTests(TestCase):
    def setUp(self):
        self.existing = MonthlyRainPrediction.objects.create(
            year=TARGET['year'],
            month=TARGET['month'],
            created_at=timezone.now() - timedelta(days=3),
            predicted_total_mm=123.0,
            summary='Existing monthly prediction.',
        )

    @override_settings(PREDICTION_AUTO_MONTHLY=True)
    @patch('predictions.services.is_monthly_model_trained', return_value=True)
    @patch('predictions.services.run_monthly_rain_prediction')
    @patch('predictions.services.next_month_target', return_value=TARGET)
    def test_auto_prediction_skips_any_existing_target_month(
        self,
        _target,
        run_prediction,
        _is_trained,
    ):
        self.assertIsNone(ensure_auto_monthly_prediction())
        run_prediction.assert_not_called()
        self.assertEqual(MonthlyRainPrediction.objects.count(), 1)

    @patch('predictions.services.predict_monthly_rain')
    @patch('predictions.services.next_month_target', return_value=TARGET)
    def test_manual_run_returns_existing_month_without_creating_duplicate(
        self,
        _target,
        predict,
    ):
        result = run_monthly_rain_prediction()

        self.assertEqual(result.pk, self.existing.pk)
        predict.assert_not_called()
        self.assertEqual(MonthlyRainPrediction.objects.count(), 1)

    @patch('predictions.services.predict_monthly_rain')
    @patch('predictions.services.next_month_target', return_value=TARGET)
    def test_forced_run_replaces_existing_month_instead_of_adding_row(
        self,
        _target,
        predict,
    ):
        predict.return_value = {
            'year': TARGET['year'],
            'month': TARGET['month'],
            'location_name': 'Test location',
            'latitude': 14.5,
            'longitude': 121.0,
            'climate_normal_mm': 100.0,
            'predicted_total_mm': 200.0,
            'predicted_rainy_days': 12,
            'rain_level': 'MODERATE',
            'will_be_rainy_month': True,
            'spring_dirt_probability_pct': 45.0,
            'spring_dirt_risk_level': 'MEDIUM',
            'predicted_dirty_spring': False,
            'dirt_reasons': [],
            'method': 'test',
            'summary': 'Recalculated prediction.',
            'recommendations': [],
            'level_probabilities_pct': {'MODERATE': 100.0},
            'climate_info': {},
            'features': {},
        }

        result = run_monthly_rain_prediction(replace_existing=True)

        self.assertEqual(result.pk, self.existing.pk)
        self.assertEqual(result.predicted_total_mm, 200.0)
        self.assertEqual(MonthlyRainPrediction.objects.count(), 1)
