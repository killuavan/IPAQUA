"""Import anonymized monthly rain predictions from a JSON file."""
import json
import math
from datetime import timezone as datetime_timezone
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils.dateparse import parse_datetime
from django.utils import timezone

from predictions.models import MonthlyRainLevel, MonthlyRainPrediction, RiskLevel


REQUIRED_FIELDS = {
    'created_at',
    'year',
    'month',
    'location_name',
    'latitude',
    'longitude',
    'climate_normal_mm',
    'predicted_total_mm',
    'predicted_rainy_days',
    'rain_level',
    'will_be_rainy_month',
    'spring_dirt_probability_pct',
    'spring_dirt_risk_level',
    'predicted_dirty_spring',
    'dirt_reasons',
    'method',
    'summary',
    'recommendations',
}


class Command(BaseCommand):
    help = 'Import anonymized monthly rain predictions without overwriting existing months.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--json-file',
            dest='json_path',
            default=str(
                Path(settings.BASE_DIR)
                / 'data'
                / 'monthly_rain_predictions_july_to_november_2026.json'
            ),
            help='Path to the monthly prediction JSON file.',
        )

    def handle(self, *args, **options):
        json_path = Path(options['json_path'])
        rows = self._read_rows(json_path)
        imported_count = 0
        skipped_count = 0

        with transaction.atomic():
            for row in rows:
                exists = MonthlyRainPrediction.objects.filter(
                    year=row['year'],
                    month=row['month'],
                ).exists()
                if exists:
                    skipped_count += 1
                    continue
                MonthlyRainPrediction.objects.create(**row)
                imported_count += 1

        self.stdout.write(self.style.SUCCESS(
            f'Imported {imported_count} monthly predictions; '
            f'skipped {skipped_count} months that already had predictions.'
        ))

    def _read_rows(self, json_path):
        try:
            with json_path.open(encoding='utf-8') as source:
                payload = json.load(source)
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise CommandError(f'Unable to read prediction JSON: {exc}') from exc

        if not isinstance(payload, list) or not payload:
            raise CommandError('Prediction JSON must contain a non-empty list of records.')

        rows = []
        seen_months = set()
        for line_number, item in enumerate(payload, start=1):
            if not isinstance(item, dict):
                raise CommandError(f'Invalid record on JSON entry {line_number}.')

            keys = set(item)
            missing = REQUIRED_FIELDS - keys
            unexpected = keys - REQUIRED_FIELDS
            if missing or unexpected:
                problems = []
                if missing:
                    problems.append(f'missing fields: {", ".join(sorted(missing))}')
                if unexpected:
                    problems.append(f'unexpected fields: {", ".join(sorted(unexpected))}')
                raise CommandError(
                    f'Invalid fields on JSON entry {line_number}: {"; ".join(problems)}.'
                )

            row = self._validate_record(item, line_number)
            month_key = (row['year'], row['month'])
            if month_key in seen_months:
                raise CommandError(
                    f'Duplicate prediction month {row["year"]}-{row["month"]:02d} '
                    f'on JSON entry {line_number}.'
                )
            seen_months.add(month_key)
            rows.append(row)

        return rows

    def _validate_record(self, item, line_number):
        def fail(message):
            raise CommandError(f'Invalid prediction on JSON entry {line_number}: {message}')

        year = item['year']
        month = item['month']
        rainy_days = item['predicted_rainy_days']
        if type(year) is not int or year < 1:
            fail('year must be a positive integer.')
        if type(month) is not int or not 1 <= month <= 12:
            fail('month must be between 1 and 12.')
        if type(rainy_days) is not int or not 0 <= rainy_days <= 31:
            fail('predicted_rainy_days must be between 0 and 31.')

        created_at = item['created_at']
        if not isinstance(created_at, str):
            fail('created_at must be a timezone-aware ISO datetime.')
        created_at = parse_datetime(created_at)
        if created_at is None or timezone.is_naive(created_at):
            fail('created_at must be a timezone-aware ISO datetime.')

        text_fields = {
            'location_name': 120,
            'rain_level': 20,
            'spring_dirt_risk_level': 20,
            'method': 40,
            'summary': 400,
        }
        for field, max_length in text_fields.items():
            value = item[field]
            if not isinstance(value, str) or len(value) > max_length:
                fail(f'{field} must be text no longer than {max_length} characters.')

        if item['rain_level'] not in MonthlyRainLevel.values:
            fail('rain_level is not a supported value.')
        if item['spring_dirt_risk_level'] not in RiskLevel.values:
            fail('spring_dirt_risk_level is not a supported value.')

        boolean_fields = ('will_be_rainy_month', 'predicted_dirty_spring')
        for field in boolean_fields:
            if not isinstance(item[field], bool):
                fail(f'{field} must be a boolean.')

        number_fields = (
            'latitude',
            'longitude',
            'climate_normal_mm',
            'predicted_total_mm',
            'spring_dirt_probability_pct',
        )
        values = {}
        for field in number_fields:
            value = item[field]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                fail(f'{field} must be a finite number.')
            value = float(value)
            if not math.isfinite(value):
                fail(f'{field} must be a finite number.')
            values[field] = value

        if not -90 <= values['latitude'] <= 90:
            fail('latitude is out of range.')
        if not -180 <= values['longitude'] <= 180:
            fail('longitude is out of range.')
        if values['climate_normal_mm'] < 0 or values['predicted_total_mm'] < 0:
            fail('rainfall values cannot be negative.')
        if not 0 <= values['spring_dirt_probability_pct'] <= 100:
            fail('spring_dirt_probability_pct must be between 0 and 100.')

        for field in ('dirt_reasons', 'recommendations'):
            value = item[field]
            if not isinstance(value, list) or any(
                not isinstance(entry, str) for entry in value
            ):
                fail(f'{field} must be a list of strings.')

        return {
            'created_at': created_at.astimezone(datetime_timezone.utc),
            'year': year,
            'month': month,
            'location_name': item['location_name'],
            'latitude': values['latitude'],
            'longitude': values['longitude'],
            'climate_normal_mm': values['climate_normal_mm'],
            'predicted_total_mm': values['predicted_total_mm'],
            'predicted_rainy_days': rainy_days,
            'rain_level': item['rain_level'],
            'will_be_rainy_month': item['will_be_rainy_month'],
            'spring_dirt_probability_pct': values['spring_dirt_probability_pct'],
            'spring_dirt_risk_level': item['spring_dirt_risk_level'],
            'predicted_dirty_spring': item['predicted_dirty_spring'],
            'dirt_reasons': item['dirt_reasons'],
            'method': item['method'],
            'summary': item['summary'],
            'recommendations': item['recommendations'],
        }
