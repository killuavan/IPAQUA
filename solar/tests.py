"""Solar app tests."""
from decimal import Decimal
from django.test import TestCase
from django.urls import reverse
from accounts.models import User
from iot.models import SensorReadingCache
from .models import SolarSystem, Battery, PowerStatus, ChargingStatus


class SolarSystemTest(TestCase):
    def test_power_calculation_and_status(self):
        s = SolarSystem.objects.create(
            panel_voltage=Decimal('24.0'),
            panel_current=Decimal('10.0'),
            power_output=Decimal('0'),
            power_consumption=Decimal('100'),
        )
        self.assertEqual(float(s.power_output), 240.0)
        self.assertEqual(s.status, PowerStatus.NORMAL)

    def test_offline_status(self):
        s = SolarSystem.objects.create(
            panel_voltage=Decimal('0'),
            panel_current=Decimal('0'),
            power_output=Decimal('0'),
        )
        self.assertEqual(s.status, PowerStatus.OFFLINE)


class BatteryTest(TestCase):
    def test_critical_battery(self):
        b = Battery.objects.create(
            name='Low Batt',
            voltage=Decimal('20'),
            percentage=Decimal('10'),
            charging_status=ChargingStatus.DISCHARGING,
        )
        self.assertEqual(b.status, PowerStatus.CRITICAL)


class BatteryPageTest(TestCase):
    def test_battery_page_uses_battery_sensor_voltage(self):
        user = User.objects.create_user(username='battery-viewer', password='pass12345')
        Battery.objects.create(
            name='Main Battery Bank',
            voltage=14.4,
            percentage=85,
        )
        SensorReadingCache.objects.create(
            reading_type='solar',
            source='demo',
            payload={'panel_voltage': 26.0},
        )
        SensorReadingCache.objects.create(
            reading_type='battery',
            source='demo',
            payload={'voltage': 14.4},
        )
        self.client.force_login(user)

        response = self.client.get(reverse('solar:battery_list'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, '14.4</span> V')
