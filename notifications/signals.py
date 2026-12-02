"""Dispatch newly created warning and critical alerts after commit."""
from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import AlertSeverity, Notification
from .sms import send_alert_sms


@receiver(post_save, sender=Notification)
def send_alert_sms_on_create(sender, instance, created, **kwargs):
    if created and instance.severity in (
        AlertSeverity.WARNING,
        AlertSeverity.CRITICAL,
    ):
        transaction.on_commit(
            lambda: send_alert_sms(instance)
        )
