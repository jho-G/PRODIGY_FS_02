"""
Signals for the employees application.

Automatically provisions and maintains an ADMIN UserProfile whenever a superuser
is created or updated (e.g., via `createsuperuser`).
"""

from django.contrib.auth.models import User
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import EmploymentEvent, LifecycleWorkflow, UserProfile


@receiver(post_save, sender=User)
def create_or_update_superuser_profile(sender, instance, created, **kwargs):
    """
    Ensure every Django superuser has an associated ADMIN UserProfile.
    Standard non-superuser accounts are provisioned via the admin panel
    or explicitly linked by application logic.
    """
    if instance.is_superuser:
        profile, created_profile = UserProfile.objects.get_or_create(
            user=instance,
            defaults={"role": "ADMIN"},
        )
        if not created_profile and profile.role != "ADMIN":
            profile.role = "ADMIN"
            profile.save(update_fields=["role"])


@receiver(post_save, sender=EmploymentEvent)
def auto_initiate_onboarding_on_hire(sender, instance, created, **kwargs):
    """
    Automatically initiate an onboarding workflow when a HIRED employment
    event is created, unless explicitly skipped or one is already active.
    """
    if not created or instance.event_type != "HIRED":
        return
    if getattr(instance, "_skip_auto_onboarding", False):
        return
    if LifecycleWorkflow.objects.filter(
        employee=instance.employee,
        workflow_type="ONBOARDING",
        status__in=LifecycleWorkflow.ACTIVE_STATUSES,
    ).exists():
        return

    from employees.services.lifecycle import initiate_onboarding

    template = getattr(instance, "_onboarding_template", None)
    initiate_onboarding(
        employee=instance.employee,
        initiated_by=instance.created_by,
        template=template,
        start_date=instance.effective_date,
        reason="Automatic new-hire onboarding",
        notes=instance.notes or "",
    )
