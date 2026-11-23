"""
Helpers to create in-app notifications for system events.

Each helper resolves the correct recipients (employee's linked user,
direct manager, HR users) and writes Notification rows. Failures are
contained so a notification problem never breaks the main operation.
"""

from django.contrib.auth.models import User

from .models import Notification
from .permissions import ROLE_ADMIN, ROLE_HR

DEFAULT_LINKS = {
    "leave": "/leave",
    "payslip": "/payroll",
    "review": "/performance",
    "document": "/employees",
    "lifecycle": "/lifecycle",
}


def _users_with_roles(*roles):
    return User.objects.filter(profile__role__in=roles, is_active=True)


def notify_employee(employee, verb, description="", link_key=None):
    """Notify the user linked to an employee record (if any)."""
    try:
        profile = getattr(employee, "user_account", None)
        if profile and profile.user_id:
            Notification.objects.create(
                recipient=profile.user,
                verb=verb,
                description=description,
                link=DEFAULT_LINKS.get(link_key, ""),
            )
    except Exception:
        pass


def notify_manager(employee, verb, description="", link_key=None):
    """Notify the direct manager of an employee (if linked to a user)."""
    try:
        manager = employee.manager
        if manager:
            profile = getattr(manager, "user_account", None)
            if profile and profile.user_id:
                Notification.objects.create(
                    recipient=profile.user,
                    verb=verb,
                    description=description,
                    link=DEFAULT_LINKS.get(link_key, ""),
                )
    except Exception:
        pass


def notify_hr(verb, description="", link_key=None, exclude_user=None):
    """Notify all active HR users and admins."""
    try:
        for user in _users_with_roles(ROLE_HR, ROLE_ADMIN):
            if exclude_user and user.id == exclude_user.id:
                continue
            Notification.objects.create(
                recipient=user,
                verb=verb,
                description=description,
                link=DEFAULT_LINKS.get(link_key, ""),
            )
    except Exception:
        pass


def notify_leave_submitted(leave):
    """New leave request: alert the manager (or HR as fallback)."""
    description = (
        f"{leave.employee.full_name} requested {leave.leave_days} working day(s) "
        f"of {leave.get_leave_type_display().lower()} leave "
        f"({leave.start_date} to {leave.end_date})."
    )
    if leave.employee.manager:
        notify_manager(
            leave.employee,
            "New leave request awaiting your approval",
            description,
            link_key="leave",
        )
    else:
        notify_hr(
            "New leave request awaiting approval",
            description,
            link_key="leave",
        )


def notify_leave_decision(leave):
    """Leave approved/rejected/cancelled: inform the requester."""
    if leave.status == "APPROVED":
        verb = f"Leave approved ({leave.leave_days} working days)"
    elif leave.status == "REJECTED":
        verb = "Leave request rejected"
    else:
        verb = "Leave request cancelled"
    notify_employee(
        leave.employee,
        verb,
        f"{leave.get_leave_type_display()} leave {leave.start_date} to {leave.end_date}.",
        link_key="leave",
    )


def notify_payslip_generated(payslip):
    """New/updated payslip: inform the employee."""
    notify_employee(
        payslip.employee,
        f"Payslip ready for {payslip.period_label}",
        f"Net pay {payslip.currency} {payslip.net_pay}.",
        link_key="payslip",
    )


def notify_review_completed(review):
    """Completed review: ask the employee to acknowledge."""
    notify_employee(
        review.employee,
        f"Performance review completed for {review.review_period}",
        "Please review and acknowledge your evaluation.",
        link_key="review",
    )


def notify_document_uploaded(document):
    """New document on file: inform HR and the employee."""
    notify_hr(
        "New employee document uploaded",
        f"{document.title} added for {document.employee.full_name}.",
        link_key="document",
    )
    notify_employee(
        document.employee,
        f"New document on file: {document.title}",
        "",
        link_key="document",
    )


def _create_dedup_notification(recipient, verb, description="", link_key="lifecycle"):
    """Create a notification unless an identical unread/recent one already exists."""
    try:
        if not recipient or not getattr(recipient, "is_active", True):
            return None
        if Notification.objects.filter(
            recipient=recipient, verb=verb, description=description
        ).exists():
            return None
        return Notification.objects.create(
            recipient=recipient,
            verb=verb,
            description=description,
            link=DEFAULT_LINKS.get(link_key, ""),
        )
    except Exception:
        return None


def notify_lifecycle_workflow_created(workflow):
    """Notify employee, direct manager, and HR when a workflow is initiated."""
    wf_label = workflow.get_workflow_type_display().lower()
    desc = (
        f"{workflow.get_workflow_type_display()} workflow started for "
        f"{workflow.employee.full_name} (start: {workflow.start_date})."
    )
    notify_employee(
        workflow.employee,
        f"Your {wf_label} workflow has started",
        desc,
        link_key="lifecycle",
    )
    notify_manager(
        workflow.employee,
        f"Team {wf_label} started: {workflow.employee.full_name}",
        desc,
        link_key="lifecycle",
    )
    notify_hr(
        f"{workflow.get_workflow_type_display()} workflow initiated",
        desc,
        link_key="lifecycle",
        exclude_user=workflow.initiated_by,
    )


def notify_task_assigned(task):
    """Notify the user assigned to a lifecycle task."""
    if not task.assigned_to:
        return
    try:
        if Notification.objects.filter(
            recipient=task.assigned_to,
            verb=f"Lifecycle task assigned: {task.title}",
            description__contains=f"#{task.id}",
        ).exists():
            return
        Notification.objects.create(
            recipient=task.assigned_to,
            verb=f"Lifecycle task assigned: {task.title}",
            description=(
                f"Task #{task.id} for {task.workflow.employee.full_name} "
                f"({task.workflow.get_workflow_type_display()}). "
                f"Due: {task.due_date or 'No deadline'}."
            ),
            link=DEFAULT_LINKS["lifecycle"],
        )
    except Exception:
        pass


def notify_task_completed(task):
    """Notify workflow initiator and HR when a task is completed."""
    desc = (
        f"Task '{task.title}' for {task.workflow.employee.full_name} "
        f"was marked completed."
    )
    notify_hr(
        f"Lifecycle task completed: {task.title}",
        desc,
        link_key="lifecycle",
        exclude_user=task.completed_by,
    )
    if task.workflow.initiated_by and (
        not task.completed_by or task.workflow.initiated_by_id != task.completed_by_id
    ):
        _create_dedup_notification(
            task.workflow.initiated_by,
            f"Lifecycle task completed: {task.title}",
            desc,
        )


def notify_task_requires_approval(task):
    """Notify HR/Admin and manager when a task requires approval."""
    desc = (
        f"Task '{task.title}' for {task.workflow.employee.full_name} "
        f"is completed and awaits approval."
    )
    notify_hr(
        f"Task approval required: {task.title}",
        desc,
        link_key="lifecycle",
    )
    notify_manager(
        task.workflow.employee,
        f"Task approval required: {task.title}",
        desc,
        link_key="lifecycle",
    )


def notify_workflow_completed(workflow):
    """Notify employee, manager, and HR when a workflow is completed."""
    wf_label = workflow.get_workflow_type_display()
    desc = f"{wf_label} workflow for {workflow.employee.full_name} is now completed."
    notify_employee(
        workflow.employee,
        f"{wf_label} workflow completed",
        desc,
        link_key="lifecycle",
    )
    notify_manager(
        workflow.employee,
        f"{wf_label} completed: {workflow.employee.full_name}",
        desc,
        link_key="lifecycle",
    )
    notify_hr(
        f"{wf_label} workflow completed",
        desc,
        link_key="lifecycle",
        exclude_user=workflow.approved_by,
    )


def notify_offboarding_deactivation_required(workflow):
    """Notify admins that an offboarding workflow is ready for account deactivation."""
    try:
        desc = (
            f"Offboarding for {workflow.employee.full_name} requires authorized "
            f"account deactivation (last working day: {workflow.last_working_day or 'N/A'})."
        )
        for admin_user in _users_with_roles(ROLE_ADMIN):
            _create_dedup_notification(
                admin_user,
                f"Account deactivation required: {workflow.employee.full_name}",
                desc,
            )
    except Exception:
        pass


def notify_task_deadline(task, overdue=False):
    """Notify assignee (and HR if overdue) with deduplication."""
    if not task.assigned_to:
        return
    if overdue:
        verb = f"Overdue lifecycle task: {task.title}"
        desc = (
            f"Task #{task.id} for {task.workflow.employee.full_name} "
            f"was due on {task.due_date}."
        )
        _create_dedup_notification(task.assigned_to, verb, desc)
        for hr_user in _users_with_roles(ROLE_HR, ROLE_ADMIN):
            _create_dedup_notification(hr_user, verb, desc)
    else:
        verb = f"Upcoming task deadline: {task.title}"
        desc = (
            f"Task #{task.id} for {task.workflow.employee.full_name} "
            f"is due on {task.due_date}."
        )
        _create_dedup_notification(task.assigned_to, verb, desc)
