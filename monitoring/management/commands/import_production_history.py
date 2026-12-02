"""Import anonymized daily production history from a CSV file."""
import csv
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from monitoring.models import WaterProduction


class Command(BaseCommand):
    help = 'Import daily water production rows from an anonymized CSV file.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--csv',
            dest='csv_path',
            default=str(Path(settings.BASE_DIR) / 'data' / 'production_history.csv'),
            help='Path to production_history.csv.',
        )
        parser.add_argument(
            '--recorded-by',
            required=True,
            help='Username of the existing Operator account to assign to imported rows.',
        )

    def handle(self, *args, **options):
        csv_path = Path(options['csv_path'])
        if not csv_path.is_file():
            raise CommandError(f'Production CSV not found: {csv_path}')

        user_model = get_user_model()
        try:
            operator = user_model.objects.get(username=options['recorded_by'])
        except user_model.DoesNotExist as exc:
            raise CommandError(
                f'User "{options["recorded_by"]}" does not exist. Create the Operator first.'
            ) from exc

        if not operator.is_active or getattr(operator, 'role', None) != 'OPERATOR':
            raise CommandError('The selected user must be an active Operator account.')

        parsed_rows = self._read_rows(csv_path, operator.role)
        created_count = 0
        skipped_count = 0
        with transaction.atomic():
            for row in parsed_rows:
                _, created = WaterProduction.objects.get_or_create(
                    date=row['date'],
                    defaults={
                        'daily_production_liters': row['daily_production_liters'],
                        'target_liters': row['target_liters'],
                        'notes': row['notes'],
                        'recorded_by': operator,
                    },
                )
                if created:
                    created_count += 1
                else:
                    skipped_count += 1

        self.stdout.write(self.style.SUCCESS(
            f'Imported {created_count} production records; '
            f'skipped {skipped_count} dates that already had records.'
        ))

    def _read_rows(self, csv_path, operator_role):
        required_fields = {
            'date',
            'daily_production_liters',
            'target_liters',
            'recorded_by_role',
            'notes',
        }
        rows = []
        seen_dates = set()
        try:
            with csv_path.open(newline='', encoding='utf-8-sig') as source:
                reader = csv.DictReader(source)
                missing_fields = required_fields - set(reader.fieldnames or [])
                if missing_fields:
                    missing = ', '.join(sorted(missing_fields))
                    raise CommandError(f'CSV is missing required columns: {missing}')

                drum_capacity = Decimal(str(settings.PRODUCTION_DRUM_CAPACITY_LITERS))
                for line_number, item in enumerate(reader, start=2):
                    try:
                        record_date = date.fromisoformat(item['date'])
                        production = Decimal(item['daily_production_liters'])
                        target = Decimal(item['target_liters'])
                    except (TypeError, ValueError, InvalidOperation) as exc:
                        raise CommandError(
                            f'Invalid date or liters value on CSV line {line_number}.'
                        ) from exc

                    if record_date in seen_dates:
                        raise CommandError(
                            f'Duplicate production date {record_date} on CSV line {line_number}.'
                        )
                    if production < 0 or target <= 0 or production % drum_capacity:
                        raise CommandError(
                            f'Invalid production or target value on CSV line {line_number}.'
                        )
                    if item['recorded_by_role'] != operator_role:
                        raise CommandError(
                            f'Recorded-by role mismatch on CSV line {line_number}.'
                        )

                    seen_dates.add(record_date)
                    rows.append({
                        'date': record_date,
                        'daily_production_liters': production,
                        'target_liters': target,
                        'notes': item['notes'] or '',
                    })
        except OSError as exc:
            raise CommandError(f'Unable to read production CSV: {exc}') from exc

        return rows
