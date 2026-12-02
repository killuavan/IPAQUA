"""Notification tests."""
import json
from unittest.mock import patch

from django.test import TestCase
from django.test import override_settings
from accounts.models import User
from .models import Notification, AlertType, AlertSeverity
from .sms import send_alert_sms


class NotificationModelTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='nuser', password='pass12345', role=User.Role.OPERATOR,
        )

    def test_mark_read_and_resolve(self):
        n = Notification.objects.create(
            title='Test Alert',
            message='Something happened',
            alert_type=AlertType.SYSTEM,
            severity=AlertSeverity.WARNING,
        )
        self.assertFalse(n.is_read)
        n.mark_read()
        self.assertTrue(n.is_read)
        n.resolve(self.user)
        self.assertTrue(n.is_resolved)
        self.assertEqual(n.resolved_by, self.user)

    @override_settings(
        TEXTBEE_API_KEY='test-api-key',
        TEXTBEE_DEVICE_ID='test-device',
        TEXTBEE_BASE_URL='https://api.textbee.dev/api/v1',
    )
    @patch('notifications.sms.urlopen')
    def test_critical_alert_sends_sms_to_active_profiles_with_phone(self, mock_urlopen):
        self.user.phone = '+639123456789'
        self.user.save(update_fields=['phone'])
        User.objects.create_user(
            username='second-operator',
            password='pass12345',
            phone='09123456780',
            is_active=True,
        )
        response = mock_urlopen.return_value.__enter__.return_value
        response.read.return_value = (
            b'{"data":{"success":true,"smsBatchId":"batch-1","recipientCount":2}}'
        )

        with self.captureOnCommitCallbacks(execute=True):
            Notification.objects.create(
                title='Critical water alert',
                message='Turbidity is high.',
                alert_type=AlertType.WATER_QUALITY,
                severity=AlertSeverity.CRITICAL,
            )

        request = mock_urlopen.call_args.args[0]
        payload = json.loads(request.data)
        self.assertEqual(
            request.full_url,
            'https://api.textbee.dev/api/v1/gateway/send-sms',
        )
        self.assertEqual(request.get_header('X-api-key'), 'test-api-key')
        self.assertEqual(
            payload['recipients'],
            ['+639123456789', '09123456780'],
        )
        self.assertIn('Turbidity is high.', payload['message'])
        self.assertEqual(payload['deviceId'], 'test-device')

    @override_settings(
        TEXTBEE_API_KEY='test-api-key',
    )
    @patch('notifications.sms.urlopen')
    def test_warning_alert_sends_sms(self, mock_urlopen):
        response = mock_urlopen.return_value.__enter__.return_value
        response.read.return_value = (
            b'{"data":{"success":true,"smsBatchId":"batch-2","recipientCount":1}}'
        )
        self.user.phone = '+639123456789'
        self.user.save(update_fields=['phone'])

        with self.captureOnCommitCallbacks(execute=True):
            Notification.objects.create(
                title='Water Quality First Level Warning',
                message=(
                    'Abnormal water quality detected. pH=7.54, TDS=100.85, '
                    'Turbidity=0.63, Temp=23.94°C. '
                    'Warning level: First Level Warning.'
                ),
                alert_type=AlertType.WATER_QUALITY,
                severity=AlertSeverity.WARNING,
            )

        payload = json.loads(mock_urlopen.call_args.args[0].data)
        self.assertEqual(
            payload['message'],
            'WARNING: Water Quality - First Level Warning\n'
            'pH 7.54 | TDS 100.85 | Turbidity 0.63 | Temp 23.94 C\n'
            'Kailangan nang palitan ang filter.',
        )
        self.assertLessEqual(len(payload['message']), 160)
        self.assertEqual(payload['recipients'], ['+639123456789'])
        mock_urlopen.assert_called_once()

    @override_settings(TEXTBEE_API_KEY='test-api-key')
    @patch('notifications.sms.urlopen')
    def test_long_water_quality_sms_keeps_filter_advice_within_limit(self, mock_urlopen):
        response = mock_urlopen.return_value.__enter__.return_value
        response.read.return_value = (
            b'{"data":{"success":true,"smsBatchId":"batch-3","recipientCount":1}}'
        )
        self.user.phone = '+639123456789'
        self.user.save(update_fields=['phone'])

        with self.captureOnCommitCallbacks(execute=True):
            Notification.objects.create(
                title='Water Quality Extremely Long Descriptive Warning Level',
                message=(
                    'Abnormal water quality detected. pH=7.54, TDS=100.85, '
                    'Turbidity=0.63, Temp=23.94°C.'
                ),
                alert_type=AlertType.WATER_QUALITY,
                severity=AlertSeverity.CRITICAL,
            )

        payload = json.loads(mock_urlopen.call_args.args[0].data)
        self.assertIn('Kailangan nang palitan ang filter.', payload['message'])
        self.assertLessEqual(len(payload['message']), 160)

    @override_settings(
        TEXTBEE_API_KEY='test-api-key',
    )
    @patch('notifications.sms.urlopen')
    def test_info_alert_does_not_send_sms(self, mock_urlopen):
        with self.captureOnCommitCallbacks(execute=True):
            Notification.objects.create(
                title='Informational alert',
                message='FYI.',
                severity=AlertSeverity.INFO,
            )

        mock_urlopen.assert_not_called()

    @override_settings(TEXTBEE_API_KEY='')
    @patch('notifications.sms.urlopen')
    def test_warning_alert_without_api_key_does_not_send(self, mock_urlopen):
        alert = Notification(
            title='Warning',
            message='Check the readings.',
            severity=AlertSeverity.WARNING,
        )

        self.assertFalse(send_alert_sms(alert))
        mock_urlopen.assert_not_called()
