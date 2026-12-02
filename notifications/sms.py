"""TextBee delivery for warning and critical system alerts."""
import json
import logging
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from django.conf import settings
from django.contrib.auth import get_user_model

from .models import AlertSeverity, AlertType

logger = logging.getLogger(__name__)

_WATER_QUALITY_METRIC = re.compile(
    r'\b(pH|TDS|Turbidity|Temp(?:erature)?)\s*=\s*([^,\s;]+)',
    re.IGNORECASE,
)


def _format_alert_sms(notification):
    severity = notification.get_severity_display().upper()
    water_quality_advice = None
    if notification.alert_type == AlertType.WATER_QUALITY:
        water_quality_advice = 'Kailangan nang palitan ang filter.'
        title = notification.title
        for prefix in ('IoT Water Quality ', 'Water Quality '):
            if title.startswith(prefix):
                title = title[len(prefix):]
                break
        heading = f'{severity}: Water Quality - {title}'

        labels = {
            'ph': 'pH',
            'tds': 'TDS',
            'turbidity': 'Turbidity',
            'temp': 'Temp',
            'temperature': 'Temp',
        }
        metrics = []
        seen = set()
        for match in _WATER_QUALITY_METRIC.finditer(notification.message):
            key = match.group(1).lower()
            if key in seen:
                continue
            seen.add(key)
            value = match.group(2).rstrip('.,')
            value = value.replace('°C', ' C').replace('°c', ' C')
            metrics.append(f'{labels[key]} {value}')
        details = ' | '.join(metrics)
        if not details:
            details = ' '.join(notification.message.split())
    else:
        heading = f'{severity}: {notification.title.strip()}'
        details = ' '.join(notification.message.split())

    heading = heading[:100]
    available = 160 - len(heading) - 1
    if water_quality_advice:
        details_available = available - len(water_quality_advice) - 1
        if len(details) > details_available:
            shortened = details[:details_available - 3].rsplit(' ', 1)[0]
            details = (shortened or details[:details_available - 3]) + '...'
        return f'{heading}\n{details}\n{water_quality_advice}'
    if not details or available < 4:
        return heading
    if len(details) > available:
        shortened = details[:available - 3].rsplit(' ', 1)[0]
        details = (shortened or details[:available - 3]) + '...'
    return f'{heading}\n{details}'


def send_alert_sms(notification):
    if notification.severity not in (AlertSeverity.WARNING, AlertSeverity.CRITICAL):
        return False

    api_key = getattr(settings, 'TEXTBEE_API_KEY', '')
    if not api_key:
        logger.warning(
            'TextBee is not configured; %s alert %s was not sent.',
            notification.severity.lower(),
            notification.pk,
        )
        return False

    user_model = get_user_model()
    phones = user_model.objects.filter(
        is_active=True,
    ).exclude(
        phone__isnull=True,
    ).exclude(
        phone__exact='',
    ).order_by('pk').values_list('phone', flat=True)
    recipients = list(dict.fromkeys(phone.strip() for phone in phones if phone.strip()))
    if not recipients:
        logger.warning(
            'Alert %s was not sent because no active profile has a phone number.',
            notification.pk,
        )
        return False

    base_url = getattr(
        settings,
        'TEXTBEE_BASE_URL',
        'https://api.textbee.dev/api/v1',
    ).rstrip('/')
    payload = {
        'message': _format_alert_sms(notification),
        'recipients': recipients,
    }
    device_id = getattr(settings, 'TEXTBEE_DEVICE_ID', '')
    if device_id:
        payload['deviceId'] = device_id

    request = Request(
        f'{base_url}/gateway/send-sms',
        data=json.dumps(payload).encode('utf-8'),
        headers={
            'x-api-key': api_key,
            'Content-Type': 'application/json',
        },
        method='POST',
    )

    try:
        with urlopen(request, timeout=10) as response:
            response_data = json.loads(response.read())
    except HTTPError as exc:
        logger.error(
            'TextBee rejected alert %s (HTTP %s).',
            notification.pk,
            exc.code,
        )
        return False
    except (URLError, TimeoutError) as exc:
        logger.error(
            'TextBee request failed for alert %s: %s',
            notification.pk,
            exc,
        )
        return False
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        logger.error(
            'TextBee returned an invalid response for alert %s: %s',
            notification.pk,
            exc,
        )
        return False

    result = response_data.get('data') if isinstance(response_data, dict) else None
    if not isinstance(result, dict) or result.get('success') is not True:
        logger.error(
            'TextBee response for alert %s did not confirm a successful send.',
            notification.pk,
        )
        return False

    batch_id = result.get('smsBatchId')
    if not isinstance(batch_id, str) or not batch_id:
        logger.warning(
            'TextBee accepted alert %s but did not return an SMS batch ID.',
            notification.pk,
        )
        return False

    logger.info(
        'TextBee queued alert %s for %s recipients (batch %s).',
        notification.pk,
        result.get('recipientCount', len(recipients)),
        batch_id,
    )
    return True
