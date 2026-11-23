"""
Service layer for Employee Onboarding & Offboarding Lifecycle Workflows.

Encapsulates transactional workflow initiation, template resolution, task
management, mandatory-task enforcement, audit logging, account deactivation,
and deadline notifications.
"""

from datetime import date, timedelta

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from employees.models import (
    AttendanceRecord,
    EmploymentEvent,
    LeaveRequest,
    LifecycleWorkflow,
    Payslip,
    WorkflowAuditLog,
    WorkflowTask,
    WorkflowTemplate,
)
from employees.notifications import (
    notify_lifecycle_workflow_created,
    notify_offboarding_deactivation_required,
    notify_task_assigned,
    notify_task_completed,
    notify_task_deadline,
    notify_task_requires_approval,
    notify_workflow_completed,
)
from employees.permissions import ROLE_ADMIN, ROLE_HR, is_hr_or_above

DEFAULT_ONBOARDING_TASKS = [
    {
        "title": "Submit identification documents",
        "description": "Upload government-issued ID or passport for verification.",
        "default_assignee_role": "EMPLOYEE",
        "priority": "HIGH",
        "due_days_offset": 3,
        "is_mandatory": True,
        "requires_approval": False,
    },
    {
        "title": "Upload employment contract",
        "description": "Upload signed employment agreement and offer letter.",
        "default_assignee_role": "HR",
        "priority": "HIGH",
        "due_days_offset": 2,
        "is_mandatory": True,
        "requires_approval": False,
    },
    {
        "title": "Complete employee information",
        "description": "Verify personal details, address, and emergency contacts.",
        "default_assignee_role": "EMPLOYEE",
        "priority": "MEDIUM",
        "due_days_offset": 3,
        "is_mandatory": True,
        "requires_approval": False,
    },
    {
        "title": "Assign department and manager",
        "description": "Confirm department placement and direct reporting manager.",
        "default_assignee_role": "HR",
        "priority": "HIGH",
        "due_days_offset": 1,
        "is_mandatory": True,
        "requires_approval": False,
    },
    {
        "title": "Create or activate employee account",
        "description": "Provision EMS login credentials, role profile, and system access.",
        "default_assignee_role": "ADMIN",
        "priority": "HIGH",
        "due_days_offset": 1,
        "is_mandatory": True,
        "requires_approval": False,
    },
    {
        "title": "Assign work shift",
        "description": "Assign the employee to an active work shift roster.",
        "default_assignee_role": "MANAGER",
        "priority": "MEDIUM",
        "due_days_offset": 2,
        "is_mandatory": True,
        "requires_approval": False,
    },
    {
        "title": "Configure salary information",
        "description": "Verify compensation, bank account, and payroll currency.",
        "default_assignee_role": "HR",
        "priority": "HIGH",
        "due_days_offset": 2,
        "is_mandatory": True,
        "requires_approval": False,
    },
    {
        "title": "Complete company orientation",
        "description": "Attend orientation session and team introduction.",
        "default_assignee_role": "EMPLOYEE",
        "priority": "MEDIUM",
        "due_days_offset": 5,
        "is_mandatory": True,
        "requires_approval": False,
    },
    {
        "title": "Review company policies",
        "description": "Read and acknowledge employee handbook and security policies.",
        "default_assignee_role": "EMPLOYEE",
        "priority": "MEDIUM",
        "due_days_offset": 7,
        "is_mandatory": True,
        "requires_approval": False,
    },
    {
        "title": "Complete onboarding checklist",
        "description": "Final HR review and sign-off on all onboarding requirements.",
        "default_assignee_role": "HR",
        "priority": "HIGH",
        "due_days_offset": 14,
        "is_mandatory": True,
        "requires_approval": True,
    },
]

DEFAULT_OFFBOARDING_TASKS = [
    {
        "title": "Record resignation or termination",
        "description": "Document official departure notice, reason, and effective date.",
        "default_assignee_role": "HR",
        "priority": "HIGH",
        "due_days_offset": 1,
        "is_mandatory": True,
        "requires_approval": False,
    },
    {
        "title": "Complete knowledge transfer",
        "description": "Document ongoing projects, credentials, and handover notes.",
        "default_assignee_role": "EMPLOYEE",
        "priority": "HIGH",
        "due_days_offset": 5,
        "is_mandatory": True,
        "requires_approval": True,
    },
    {
        "title": "Return company equipment",
        "description": "Return laptop, access badges, keys, and company property.",
        "default_assignee_role": "EMPLOYEE",
        "priority": "HIGH",
        "due_days_offset": 7,
        "is_mandatory": True,
        "requires_approval": False,
    },
    {
        "title": "Revoke application and system access",
        "description": "Schedule revocation of SSO, email, VPN, and repository access.",
        "default_assignee_role": "ADMIN",
        "priority": "CRITICAL",
        "due_days_offset": 7,
        "is_mandatory": True,
        "requires_approval": False,
    },
    {
        "title": "Review outstanding attendance records",
        "description": "Verify timesheets, flagged punches, and overtime up to last day.",
        "default_assignee_role": "MANAGER",
        "priority": "MEDIUM",
        "due_days_offset": 5,
        "is_mandatory": True,
        "requires_approval": False,
    },
    {
        "title": "Calculate remaining leave balance",
        "description": "Audit unused annual and comp-off leave days for settlement.",
        "default_assignee_role": "HR",
        "priority": "MEDIUM",
        "due_days_offset": 5,
        "is_mandatory": True,
        "requires_approval": False,
    },
    {
        "title": "Calculate final salary and outstanding payments",
        "description": "Compute prorated salary, overtime, and leave encashment.",
        "default_assignee_role": "HR",
        "priority": "HIGH",
        "due_days_offset": 7,
        "is_mandatory": True,
        "requires_approval": True,
    },
    {
        "title": "Complete payroll settlement",
        "description": "Generate and approve final settlement payslip.",
        "default_assignee_role": "HR",
        "priority": "HIGH",
        "due_days_offset": 10,
        "is_mandatory": True,
        "requires_approval": False,
    },
    {
        "title": "Conduct exit interview",
        "description": "Hold exit interview and record feedback.",
        "default_assignee_role": "HR",
        "priority": "MEDIUM",
        "due_days_offset": 7,
        "is_mandatory": False,
        "requires_approval": False,
    },
    {
        "title": "Complete final HR approval",
        "description": "Verify all offboarding steps and approve final clearance.",
        "default_assignee_role": "HR",
        "priority": "CRITICAL",
        "due_days_offset": 14,
        "is_mandatory": True,
        "requires_approval": True,
    },
]


def record_audit(
    workflow,
    action,
    actor=None,
    task=None,
    previous_status="",
    new_status="",
    previous_assignee=None,
    new_assignee=None,
    details="",
):
    """Create an immutable WorkflowAuditLog entry."""
    return WorkflowAuditLog.objects.create(
        workflow=workflow,
        task=task,
        actor=actor,
        action=action,
        previous_status=previous_status,
        new_status=new_status,
        previous_assignee=previous_assignee,
        new_assignee=new_assignee,
        details=details,
    )


def select_template(workflow_type, employee, explicit_template=None):
    """
    Resolve the most specific active WorkflowTemplate for the given employee,
    falling back from department+role -> department -> role -> default global.
    """
    if explicit_template is not None:
        if explicit_template.workflow_type != workflow_type:
            raise ValidationError(
                f"Template '{explicit_template.name}' is for "
                f"{explicit_template.workflow_type}, not {workflow_type}."
            )
        if not explicit_template.is_active:
            raise ValidationError(
                f"Template '{explicit_template.name}' is inactive."
            )
        return explicit_template

    base_qs = WorkflowTemplate.objects.filter(
        workflow_type=workflow_type, is_active=True
    )
    dept = employee.department
    role = (employee.position or "").strip()

    if dept and role:
        match = base_qs.filter(department=dept, job_role__iexact=role).first()
        if match:
            return match
    if dept:
        match = base_qs.filter(department=dept, job_role="").first()
        if match:
            return match
    if role:
        match = base_qs.filter(department__isnull=True, job_role__iexact=role).first()
        if match:
            return match
    default_tpl = base_qs.filter(
        department__isnull=True, job_role="", is_default=True
    ).first()
    if default_tpl:
        return default_tpl
