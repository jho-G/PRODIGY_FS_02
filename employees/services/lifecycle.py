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
