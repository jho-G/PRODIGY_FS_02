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
            raise ValidationError(f"Template '{explicit_template.name}' is inactive.")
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
    return base_qs.filter(department__isnull=True, job_role="").first()


def resolve_assignee_for_role(role, employee, initiated_by=None):
    """Resolve a concrete User account for a template task's default_assignee_role."""
    if role == "EMPLOYEE":
        return employee.user
    if role == "MANAGER":
        if employee.manager:
            return employee.manager.user
        return None
    if role == "HR":
        if initiated_by and is_hr_or_above(initiated_by):
            return initiated_by
        return (
            User.objects.filter(profile__role=ROLE_HR, is_active=True)
            .order_by("id")
            .first()
        )
    if role == "ADMIN":
        if initiated_by and (
            getattr(getattr(initiated_by, "profile", None), "role", None) == ROLE_ADMIN
            or initiated_by.is_superuser
        ):
            return initiated_by
        return (
            User.objects.filter(profile__role=ROLE_ADMIN, is_active=True)
            .order_by("id")
            .first()
        )
    return None


def _create_tasks_for_workflow(workflow, template, start_date, initiated_by):
    """Populate WorkflowTask rows from a template or built-in defaults."""
    if template and template.tasks.exists():
        task_specs = [
            {
                "title": t.title,
                "description": t.description,
                "default_assignee_role": t.default_assignee_role,
                "priority": t.priority,
                "due_days_offset": t.due_days_offset,
                "is_mandatory": t.is_mandatory,
                "requires_approval": t.requires_approval,
                "order": t.order or idx,
            }
            for idx, t in enumerate(template.tasks.all(), start=1)
        ]
    else:
        defaults = (
            DEFAULT_ONBOARDING_TASKS
            if workflow.workflow_type == "ONBOARDING"
            else DEFAULT_OFFBOARDING_TASKS
        )
        task_specs = [
            {**spec, "order": idx} for idx, spec in enumerate(defaults, start=1)
        ]

    created_tasks = []
    for spec in task_specs:
        assignee = resolve_assignee_for_role(
            spec["default_assignee_role"], workflow.employee, initiated_by
        )
        due_date = start_date + timedelta(days=spec["due_days_offset"])
        task = WorkflowTask.objects.create(
            workflow=workflow,
            title=spec["title"],
            description=spec["description"],
            assigned_to=assignee,
            assigned_role=spec["default_assignee_role"],
            priority=spec["priority"],
            due_date=due_date,
            is_mandatory=spec["is_mandatory"],
            requires_approval=spec["requires_approval"],
            order=spec["order"],
        )
        created_tasks.append(task)
        record_audit(
            workflow,
            action="TASK_CREATED",
            actor=initiated_by,
            task=task,
            new_status=task.status,
            new_assignee=assignee,
            details=f"Task '{task.title}' created (due {due_date}).",
        )
        if assignee:
            notify_task_assigned(task)
    return created_tasks


@transaction.atomic
def initiate_onboarding(
    employee,
    initiated_by=None,
    template=None,
    start_date=None,
    target_completion_date=None,
    reason="",
    notes="",
):
    """Initiate an onboarding workflow for an employee inside a DB transaction."""
    if LifecycleWorkflow.objects.filter(
        employee=employee,
        workflow_type="ONBOARDING",
        status__in=LifecycleWorkflow.ACTIVE_STATUSES,
    ).exists():
        raise ValidationError(
            f"An active onboarding workflow already exists for {employee.full_name}."
        )

    effective_start = start_date or employee.hire_date or date.today()
    resolved_template = select_template("ONBOARDING", employee, template)
    target_date = target_completion_date or (effective_start + timedelta(days=14))

    try:
        workflow = LifecycleWorkflow.objects.create(
            employee=employee,
            workflow_type="ONBOARDING",
            template=resolved_template,
            status="IN_PROGRESS",
            start_date=effective_start,
            target_completion_date=target_date,
            initiated_by=initiated_by,
            reason=reason or "New hire onboarding",
            notes=notes,
        )
    except IntegrityError as exc:
        raise ValidationError(
            f"An active onboarding workflow already exists for {employee.full_name}."
        ) from exc

    record_audit(
        workflow,
        action="WORKFLOW_INITIATED",
        actor=initiated_by,
        new_status=workflow.status,
        details=(
            f"Onboarding initiated"
            f"{f' using template {resolved_template.name}' if resolved_template else ''}."
        ),
    )
    EmploymentEvent.objects.create(
        employee=employee,
        event_type="ONBOARDING_STARTED",
        effective_date=effective_start,
        notes=reason or "Onboarding workflow initiated.",
        created_by=initiated_by,
    )

    _create_tasks_for_workflow(
        workflow, resolved_template, effective_start, initiated_by
    )
    notify_lifecycle_workflow_created(workflow)
    return workflow


@transaction.atomic
def initiate_offboarding(
    employee,
    initiated_by,
    reason,
    last_working_day,
    template=None,
    start_date=None,
    target_completion_date=None,
    notes="",
):
    """
    Initiate a structured offboarding workflow without deleting the employee
    or prematurely deactivating their user account.
    """
    if not reason or not reason.strip():
        raise ValidationError("A departure reason is required to initiate offboarding.")
    if not last_working_day:
        raise ValidationError("Last working day is required to initiate offboarding.")

    if LifecycleWorkflow.objects.filter(
        employee=employee,
        workflow_type="OFFBOARDING",
        status__in=LifecycleWorkflow.ACTIVE_STATUSES,
    ).exists():
        raise ValidationError(
            f"An active offboarding workflow already exists for {employee.full_name}."
        )

    effective_start = start_date or date.today()
    resolved_template = select_template("OFFBOARDING", employee, template)
    target_date = target_completion_date or last_working_day

    try:
        workflow = LifecycleWorkflow.objects.create(
            employee=employee,
            workflow_type="OFFBOARDING",
            template=resolved_template,
            status="IN_PROGRESS",
            start_date=effective_start,
            target_completion_date=target_date,
            last_working_day=last_working_day,
            initiated_by=initiated_by,
            reason=reason.strip(),
            notes=notes,
        )
    except IntegrityError as exc:
        raise ValidationError(
            f"An active offboarding workflow already exists for {employee.full_name}."
        ) from exc

    record_audit(
        workflow,
        action="WORKFLOW_INITIATED",
        actor=initiated_by,
        new_status=workflow.status,
        details=(
            f"Offboarding initiated (reason: {reason.strip()}, "
            f"last working day: {last_working_day})."
        ),
    )
    EmploymentEvent.objects.create(
        employee=employee,
        event_type="OFFBOARDING_STARTED",
        effective_date=effective_start,
        notes=f"Offboarding started: {reason.strip()} (LWD: {last_working_day}).",
        created_by=initiated_by,
    )

    _create_tasks_for_workflow(
        workflow, resolved_template, effective_start, initiated_by
    )
    notify_lifecycle_workflow_created(workflow)
    notify_offboarding_deactivation_required(workflow)
    return workflow


@transaction.atomic
def update_task_status(task, new_status, actor, completion_notes=None):
    """Transition a task's status with audit trail and workflow state updates."""
    workflow = task.workflow
    if workflow.status in ("COMPLETED", "CANCELLED"):
        raise ValidationError(
            f"Cannot update tasks on a {workflow.status.lower()} workflow."
        )

    old_status = task.status
    task.status = new_status
    if completion_notes is not None:
        task.completion_notes = completion_notes

    if new_status == "COMPLETED":
        task.completed_at = timezone.now()
        task.completed_by = actor
    else:
        task.completed_at = None
        task.completed_by = None

    task.save()

    record_audit(
        workflow,
        action="TASK_STATUS_CHANGED",
        actor=actor,
        task=task,
        previous_status=old_status,
        new_status=new_status,
        details=completion_notes
        or f"Status changed from {old_status} to {new_status}.",
    )

    if new_status == "COMPLETED":
        if task.requires_approval and not task.approved_at:
            notify_task_requires_approval(task)
        else:
            notify_task_completed(task)

        # Move workflow to PENDING_APPROVAL if all mandatory tasks are now done
        if (
            workflow.status == "IN_PROGRESS"
            and not workflow.tasks.filter(is_mandatory=True)
            .exclude(status="COMPLETED")
            .exists()
        ):
            prev_wf_status = workflow.status
            workflow.status = "PENDING_APPROVAL"
            workflow.save(update_fields=["status", "updated_at"])
            record_audit(
                workflow,
                action="WORKFLOW_READY_FOR_APPROVAL",
                actor=actor,
                previous_status=prev_wf_status,
                new_status="PENDING_APPROVAL",
                details="All mandatory tasks completed; awaiting final approval.",
            )

    return task


@transaction.atomic
def assign_task(task, new_assignee, actor):
    """Assign or reassign a workflow task and log the change."""
    workflow = task.workflow
    if workflow.status in ("COMPLETED", "CANCELLED"):
        raise ValidationError(
            f"Cannot reassign tasks on a {workflow.status.lower()} workflow."
        )
    old_assignee = task.assigned_to
    task.assigned_to = new_assignee
    task.save(update_fields=["assigned_to", "updated_at"])

    record_audit(
        workflow,
        action="TASK_ASSIGNED",
        actor=actor,
        task=task,
        previous_assignee=old_assignee,
        new_assignee=new_assignee,
        details=(
            f"Assigned from {old_assignee.username if old_assignee else 'Unassigned'} "
            f"to {new_assignee.username if new_assignee else 'Unassigned'}."
        ),
    )
    if new_assignee and (not old_assignee or old_assignee.id != new_assignee.id):
        notify_task_assigned(task)
    return task


@transaction.atomic
def approve_task(task, actor, notes=""):
    """Approve a completed task that requires approval."""
    if task.status != "COMPLETED":
        raise ValidationError("Task must be completed before it can be approved.")
    task.approved_by = actor
    task.approved_at = timezone.now()
    if notes:
        task.completion_notes = (
            f"{task.completion_notes}\n[Approved] {notes}".strip()
            if task.completion_notes
            else f"[Approved] {notes}"
        )
    task.save()
    record_audit(
        task.workflow,
        action="TASK_APPROVED",
        actor=actor,
        task=task,
        previous_status=task.status,
        new_status=task.status,
        details=notes or f"Task '{task.title}' approved.",
    )
    return task


@transaction.atomic
def complete_workflow(workflow, actor, notes=""):
    """
    Approve and mark a workflow COMPLETED.
    Blocks completion if any mandatory task is not COMPLETED or lacks required approval.
    """
    if workflow.status == "COMPLETED":
        raise ValidationError("Workflow is already completed.")
    if workflow.status == "CANCELLED":
        raise ValidationError("Cancelled workflows cannot be completed.")

    incomplete_mandatory = workflow.tasks.filter(is_mandatory=True).exclude(
        status="COMPLETED"
    )
    if incomplete_mandatory.exists():
        titles = ", ".join(incomplete_mandatory.values_list("title", flat=True)[:5])
        raise ValidationError(
            f"Cannot complete workflow while mandatory tasks remain incomplete: {titles}."
        )

    unapproved = workflow.tasks.filter(
        is_mandatory=True, requires_approval=True, approved_at__isnull=True
    )
    if unapproved.exists():
        titles = ", ".join(unapproved.values_list("title", flat=True)[:5])
        raise ValidationError(
            f"Mandatory tasks require approval before completion: {titles}."
        )

    prev_status = workflow.status
    now = timezone.now()
    workflow.status = "COMPLETED"
    workflow.completed_at = now
    workflow.approved_by = actor
    workflow.approved_at = now
    if notes:
        workflow.notes = (
            f"{workflow.notes}\n{notes}".strip() if workflow.notes else notes
        )
    workflow.save()

    record_audit(
        workflow,
        action="WORKFLOW_COMPLETED",
        actor=actor,
        previous_status=prev_status,
        new_status="COMPLETED",
        details=notes or "Workflow approved and marked completed.",
    )

    event_type = (
        "ONBOARDING_COMPLETED"
        if workflow.workflow_type == "ONBOARDING"
        else "OFFBOARDING_COMPLETED"
    )
    EmploymentEvent.objects.create(
        employee=workflow.employee,
        event_type=event_type,
        effective_date=date.today(),
        notes=notes or f"{workflow.get_workflow_type_display()} completed.",
        created_by=actor,
    )
    notify_workflow_completed(workflow)
    return workflow


@transaction.atomic
def cancel_workflow(workflow, actor, reason=""):
    """Cancel an active workflow with audit trail."""
    if workflow.status == "COMPLETED":
        raise ValidationError("Completed workflows cannot be cancelled.")
    if workflow.status == "CANCELLED":
        raise ValidationError("Workflow is already cancelled.")

    prev_status = workflow.status
    workflow.status = "CANCELLED"
    workflow.cancelled_by = actor
    workflow.cancelled_at = timezone.now()
    if reason:
        workflow.notes = (
            f"{workflow.notes}\n[Cancelled] {reason}".strip()
            if workflow.notes
            else f"[Cancelled] {reason}"
        )
    workflow.save()

    record_audit(
        workflow,
        action="WORKFLOW_CANCELLED",
        actor=actor,
        previous_status=prev_status,
        new_status="CANCELLED",
        details=reason or "Workflow cancelled.",
    )
    return workflow


@transaction.atomic
def deactivate_employee_account(workflow, actor, force=False):
    """
    Authorized, auditable account deactivation for an offboarding workflow.
    Preserves the Employee record and all historical attendance, leave,
    payroll, and performance records.
    """
    if workflow.workflow_type != "OFFBOARDING":
        raise ValidationError(
            "Account deactivation is only applicable to offboarding workflows."
        )
    if workflow.status == "CANCELLED":
        raise ValidationError("Cannot deactivate account for a cancelled workflow.")
    if workflow.account_deactivated:
        raise ValidationError("Account has already been deactivated for this workflow.")

    today = date.today()
    if not force and workflow.last_working_day and workflow.last_working_day > today:
        raise ValidationError(
            f"Cannot deactivate account before last working day ({workflow.last_working_day})."
        )

    employee = workflow.employee
    linked_user = employee.user
    if linked_user and linked_user.is_active:
        linked_user.is_active = False
        linked_user.save(update_fields=["is_active"])

    if employee.is_active:
        employee.is_active = False
        employee.save(update_fields=["is_active"])

    now = timezone.now()
    workflow.account_deactivated = True
    workflow.account_deactivated_at = now
    workflow.account_deactivated_by = actor
    workflow.save(
        update_fields=[
            "account_deactivated",
            "account_deactivated_at",
            "account_deactivated_by",
            "updated_at",
        ]
    )

    record_audit(
        workflow,
        action="ACCOUNT_DEACTIVATED",
        actor=actor,
        details=(
            f"Deactivated login and employee status for {employee.full_name} "
            f"(historical records preserved)."
        ),
    )
    EmploymentEvent.objects.create(
        employee=employee,
        event_type="ACCOUNT_DEACTIVATED",
        effective_date=today,
        notes="Employee account deactivated via offboarding workflow.",
        created_by=actor,
    )
    EmploymentEvent.objects.create(
        employee=employee,
        event_type="EXIT",
        effective_date=workflow.last_working_day or today,
        notes=workflow.reason or "Offboarding exit.",
        created_by=actor,
    )
    return workflow


def get_offboarding_hr_summary(employee):
    """
    Read-only summary of outstanding leave, attendance, and latest payroll
    for authorized HR/Admin review during offboarding.
    """
    pending_leaves = LeaveRequest.objects.filter(
        employee=employee, status="PENDING"
    ).count()
    latest_payslip = Payslip.objects.filter(employee=employee).first()
    flagged_attendance = AttendanceRecord.objects.filter(
        employee=employee, is_flagged=True
    ).count()
    return {
        "employee_id": employee.id,
        "employee_name": employee.full_name,
        "annual_leave_days": employee.annual_leave_days,
        "annual_leave_remaining": employee.annual_leave_remaining,
        "comp_off_days": float(employee.comp_off_days),
        "pending_leave_requests": pending_leaves,
        "flagged_attendance_records": flagged_attendance,
        "latest_payslip": (
            {
                "id": latest_payslip.id,
                "period": latest_payslip.period_label,
                "net_pay": float(latest_payslip.net_pay),
                "currency": latest_payslip.currency,
            }
            if latest_payslip
            else None
        ),
    }


def check_task_deadlines(approaching_days=2):
    """
    Scan active workflow tasks for approaching deadlines and overdue tasks,
    generating deduplicated notifications.
    """
    today = date.today()
    horizon = today + timedelta(days=approaching_days)
    active_tasks = (
        WorkflowTask.objects.select_related(
            "workflow", "workflow__employee", "assigned_to"
        )
        .filter(
            workflow__status__in=LifecycleWorkflow.ACTIVE_STATUSES,
            due_date__isnull=False,
        )
        .exclude(status="COMPLETED")
    )

    overdue_count = 0
    approaching_count = 0
    for task in active_tasks:
        if task.due_date < today:
            notify_task_deadline(task, overdue=True)
            overdue_count += 1
        elif task.due_date <= horizon:
            notify_task_deadline(task, overdue=False)
            approaching_count += 1
    return {"overdue": overdue_count, "approaching": approaching_count}
