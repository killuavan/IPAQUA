from unittest.mock import patch

import numpy as np
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from predictions import monthly_rain


class _ConstantRegressor:
    def __init__(self, value):
        self.value = value

    def predict(self, features):
        return np.array([self.value])


class _ConstantClassifier:
    classes_ = np.array([0, 1, 2])

    def predict(self, features):
        return np.array([1])

    def predict_proba(self, features):
        return np.array([[0.1, 0.8, 0.1]])


class MonthlyRainClimatologyModeTests(SimpleTestCase):
    def test_baseline_level_is_not_overwritten_by_regression_estimate(self):
        bundle = {
            'classifier': object(),
            'regressor_mm': _ConstantRegressor(300.0),
            'regressor_days': _ConstantRegressor(5.0),
            'level_map': {0: 'DRY', 1: 'MODERATE', 2: 'WET'},
            'classifier_mode': 'climatology',
            'monthly_climatology_mm': {1: 50.0},
            'monthly_level_probabilities': {
                1: {'DRY': 62.5, 'MODERATE': 25.0, 'WET': 12.5},
            },
        }
        dirt_risk = {
            'spring_dirt_probability_pct': 10.0,
            'spring_dirt_risk_level': 'LOW',
            'predicted_dirty_spring': False,
            'reasons': [],
            'recommendations': [],
            'method': 'test',
        }

        with (
            patch.object(monthly_rain, 'is_monthly_model_trained', return_value=True),
            patch.object(monthly_rain, 'monthly_model_path', return_value='model.joblib'),
            patch('joblib.load', return_value=bundle),
            patch.object(monthly_rain, 'fetch_climate_normal_mm', return_value=(100.0, {})),
            patch.object(monthly_rain, '_location', return_value={
                'name': 'Test location',
                'lat': 14.5,
                'lon': 121.0,
            }),
            patch.object(monthly_rain, 'estimate_monthly_spring_dirt_risk', return_value=dirt_risk),
        ):
            result = monthly_rain.predict_monthly_rain(2025, 1)

        self.assertEqual(result['rain_level'], 'DRY')
        self.assertEqual(result['predicted_total_mm'], 230.0)
        self.assertEqual(result['method'], 'hybrid_climatology_monthly')
        self.assertEqual(result['level_probabilities_pct']['DRY'], 62.5)


class MonthlyRainClassifierModeTests(SimpleTestCase):
    def test_classifier_level_is_not_overwritten_by_amount_estimate(self):
        bundle = {
            'classifier': _ConstantClassifier(),
            'regressor_mm': _ConstantRegressor(300.0),
            'regressor_days': _ConstantRegressor(5.0),
            'level_map': {0: 'DRY', 1: 'MODERATE', 2: 'WET'},
            'classifier_mode': 'ml',
        }
        dirt_risk = {
            'spring_dirt_probability_pct': 10.0,
            'spring_dirt_risk_level': 'LOW',
            'predicted_dirty_spring': False,
            'reasons': [],
            'recommendations': [],
            'method': 'test',
        }

        with (
            patch.object(monthly_rain, 'is_monthly_model_trained', return_value=True),
            patch.object(monthly_rain, 'monthly_model_path', return_value='model.joblib'),
            patch('joblib.load', return_value=bundle),
            patch.object(monthly_rain, 'fetch_climate_normal_mm', return_value=(300.0, {})),
            patch.object(monthly_rain, '_location', return_value={
                'name': 'Test location',
                'lat': 14.5,
                'lon': 121.0,
            }),
            patch.object(monthly_rain, 'estimate_monthly_spring_dirt_risk', return_value=dirt_risk),
        ):
            result = monthly_rain.predict_monthly_rain(2025, 1)

        self.assertEqual(result['rain_level'], 'MODERATE')
        self.assertEqual(result['predicted_total_mm'], 300.0)
        self.assertEqual(result['level_probabilities_pct']['MODERATE'], 80.0)
        self.assertIn('amount-based estimate is WET', result['summary'])


class PredictionDashboardAccuracyTests(TestCase):
    def test_displays_holdout_accuracy_from_model_metadata(self):
        user = get_user_model().objects.create_user(
            username='prediction-dashboard-test',
            password='test-password',
        )
        context = {
            'auto_predict_enabled': False,
            'monthly_ml_trained': True,
            'monthly_test_accuracy_label': '82.5% (33/40 months)',
            'predict_target': {
                'current_month_label': 'November 2026',
                'month_label': 'December 2026',
            },
            'latest_monthly': None,
            'recent_monthly': [],
        }

        with (
            patch('predictions.views.ensure_auto_monthly_prediction', return_value=None),
            patch('predictions.views.dashboard_context', return_value=context),
        ):
            self.client.force_login(user)
            response = self.client.get(reverse('predictions:dashboard'))

        self.assertContains(response, 'Test accuracy: 82.5% (33/40 months)')
