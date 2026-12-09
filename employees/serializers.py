import contextlib

from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from rest_framework import serializers

from .models import (
    AttendanceRecord,
    Department,
    Employee,
    EmployeeDocument,
    EmploymentEvent,
    Holiday,
    LeaveRequest,
    LifecycleWorkflow,
    Notification,
    OfficeLocation,
    OvertimeRecord,
    Payslip,
    PerformanceReview,
    Shift,
    ShiftAssignment,
    WorkflowAttachment,
    WorkflowAuditLog,
    WorkflowTask,
    WorkflowTemplate,
    WorkflowTemplateTask,
    working_days_between,
)
from .permissions import get_role, is_hr_or_above


class UserSerializer(serializers.ModelSerializer):
    role = serializers.SerializerMethodField()
    employee_id = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "email",
            "first_name",
            "last_name",
            "role",
            "employee_id",
        ]

    def get_role(self, obj):
        return get_role(obj)

    def get_employee_id(self, obj):
        """Employee record id linked to this login (null for pure admins)."""
        profile = getattr(obj, "profile", None)
        if profile and profile.employee_id:
            return profile.employee_id
        return None


class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(required=True)
    password = serializers.CharField(required=True, write_only=True)

    def validate(self, attrs):
        username = attrs.get("username")
        password = attrs.get("password")

        if username and password:
            user = authenticate(username=username, password=password)
            if not user:
                raise serializers.ValidationError("Invalid username or password.")
            if not user.is_active:
                raise serializers.ValidationError("User account is disabled.")
            attrs["user"] = user
            return attrs
        raise serializers.ValidationError('Must include "username" and "password".')


class EmployeeDocumentSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name", read_only=True)
    uploaded_by_username = serializers.CharField(
        source="uploaded_by.username", read_only=True
    )
    file_name = serializers.CharField(source="file.name", read_only=True)
    file_size = serializers.SerializerMethodField()
    file_url = serializers.SerializerMethodField()

    class Meta:
        model = EmployeeDocument
        fields = [
            "id",
            "employee",
            "employee_name",
            "document_type",
            "title",
            "file",
            "file_name",
            "file_size",
            "file_url",
            "uploaded_by",
            "uploaded_by_username",
            "uploaded_at",
        ]
        read_only_fields = [
            "id",
            "file_name",
            "file_size",
            "file_url",
            "uploaded_by",
            "uploaded_by_username",
            "uploaded_at",
        ]

    def get_file_size(self, obj):
        try:
            return obj.file.size
        except (ValueError, OSError):
            return 0

    def get_file_url(self, obj):
        try:
            if obj.file:
                return f"/api/documents/{obj.id}/download/"
            return None
        except ValueError:
            return None

    def validate_file(self, value):
        """Restrict uploads to common document formats and 10 MB."""
        max_bytes = 10 * 1024 * 1024
        allowed = {
            "pdf",
            "png",
            "jpg",
            "jpeg",
            "doc",
            "docx",
            "xls",
            "xlsx",
        }
        ext = value.name.rsplit(".", 1)[-1].lower() if "." in value.name else ""
        if ext not in allowed:
            raise serializers.ValidationError(
                f'Unsupported file type "-{ext}". Allowed: {", ".join(sorted(allowed))}.'
            )
        if value.size > max_bytes:
            raise serializers.ValidationError("File exceeds the 10 MB limit.")
        return value


class EmploymentEventSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name", read_only=True)
    employee_id_code = serializers.CharField(
        source="employee.employee_id", read_only=True
    )
    previous_department_name = serializers.CharField(
        source="previous_department.name", read_only=True
    )
    new_department_name = serializers.CharField(
        source="new_department.name", read_only=True
    )
    created_by_username = serializers.CharField(
        source="created_by.username", read_only=True
    )

    class Meta:
        model = EmploymentEvent
        fields = [
            "id",
            "employee",
            "employee_name",
            "employee_id_code",
            "event_type",
            "effective_date",
            "notes",
            "previous_department",
            "previous_department_name",
            "new_department",
            "new_department_name",
            "previous_position",
            "new_position",
            "previous_salary",
            "new_salary",
            "created_by",
            "created_by_username",
            "created_at",
        ]
        read_only_fields = [field for field in fields]


class NotificationSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notification
        fields = ["id", "verb", "description", "link", "is_read", "created_at"]
        read_only_fields = ["id", "created_at"]


class HolidaySerializer(serializers.ModelSerializer):
    class Meta:
        model = Holiday
        fields = ["id", "name", "date", "description", "created_at"]
        read_only_fields = ["created_at"]

    def validate_date(self, value):
        instance = getattr(self, "instance", None)
        query = Holiday.objects.filter(date=value)
        if instance:
            query = query.exclude(pk=instance.pk)
        if query.exists():
            raise serializers.ValidationError("A holiday already exists on this date.")
        return value


class DepartmentSerializer(serializers.ModelSerializer):
    employee_count = serializers.SerializerMethodField()
    total_monthly_payroll = serializers.SerializerMethodField()

    class Meta:
        model = Department
        fields = [
            "id",
            "name",
            "description",
            "employee_count",
            "total_monthly_payroll",
        ]

    def get_employee_count(self, obj):
        return obj.employee_set.filter(is_active=True).count()

    def get_total_monthly_payroll(self, obj):
        from django.db.models import Sum

        total = obj.employee_set.filter(is_active=True).aggregate(
            t=Sum("salary_monthly")
        )["t"]
        return float(total or 0)


class EmployeeSerializer(serializers.ModelSerializer):
    department_name = serializers.CharField(source="department.name", read_only=True)
    department_detail = DepartmentSerializer(source="department", read_only=True)
    created_by_username = serializers.CharField(
        source="created_by.username", read_only=True
    )
    full_name = serializers.ReadOnlyField()
    age = serializers.ReadOnlyField()
    years_of_service = serializers.ReadOnlyField()
    effective_experience_years = serializers.ReadOnlyField()
    annual_leave_remaining = serializers.ReadOnlyField()
    monthly_salary = serializers.DecimalField(
        source="salary_monthly", max_digits=10, decimal_places=2, read_only=True
    )
    is_active = serializers.BooleanField(default=True)

    class Meta:
        model = Employee
        fields = [
            "id",
            "employee_id",
            "first_name",
            "last_name",
            "full_name",
            "email",
            "phone_number",
            "date_of_birth",
            "age",
            "gender",
            "address",
            "emergency_contact_name",
            "emergency_contact_phone",
            "emergency_contact_relation",
            "department",
            "department_name",
            "department_detail",
            "position",
            "hire_date",
            "employment_status",
            "salary",  # annual
            "monthly_salary",  # per month
            "salary_monthly",  # writable alias
            "currency",
            "bank_account",
            "total_experience_years",
            "years_of_service",
            "effective_experience_years",
            "annual_leave_days",
            "annual_leave_remaining",
            "comp_off_days",
            "created_by",
            "created_by_username",
            "created_at",
            "updated_at",
            "is_active",
        ]
        read_only_fields = [
            "id",
            "full_name",
            "age",
            "years_of_service",
            "effective_experience_years",
            "annual_leave_remaining",
            "comp_off_days",
            "department_name",
            "department_detail",
            "created_by",
            "created_by_username",
            "created_at",
            "updated_at",
        ]

    def validate_employee_id(self, value):
        instance = getattr(self, "instance", None)
        query = Employee.objects.filter(employee_id=value)
        if instance:
            query = query.exclude(pk=instance.pk)
        if query.exists():
            raise serializers.ValidationError(
                "An employee with this Employee ID already exists."
            )
        return value

    def validate_email(self, value):
        instance = getattr(self, "instance", None)
        query = Employee.objects.filter(email=value)
        if instance:
            query = query.exclude(pk=instance.pk)
        if query.exists():
            raise serializers.ValidationError(
                "An employee with this email already exists."
            )
        return value

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        request = self.context.get("request")
        user = getattr(request, "user", None) if request else None

        # Redact compensation & bank data for users who are not HR/Admin and not viewing their own profile
        can_view_confidential = False
        if user and user.is_authenticated:
            if is_hr_or_above(user):
                can_view_confidential = True
            else:
                profile = getattr(user, "profile", None)
                if profile and profile.employee_id == instance.id:
                    can_view_confidential = True

        if not can_view_confidential:
            ret["salary"] = None
            ret["monthly_salary"] = None
            ret["salary_monthly"] = None
            ret["bank_account"] = ""
            ret["emergency_contact_phone"] = ""

        return ret


class LeaveRequestSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name", read_only=True)
    employee_id_code = serializers.CharField(
        source="employee.employee_id", read_only=True
    )
    reviewed_by_username = serializers.CharField(
        source="reviewed_by.username", read_only=True
    )

    class Meta:
        model = LeaveRequest
        fields = [
            "id",
            "employee",
            "employee_name",
            "employee_id_code",
            "leave_type",
            "start_date",
            "end_date",
            "days_count",
            "leave_days",
            "reason",
            "status",
            "reviewed_by",
            "reviewed_by_username",
            "reviewed_at",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "days_count",
            "leave_days",
            "status",
            "reviewed_by",
            "reviewed_by_username",
            "reviewed_at",
            "created_at",
            "updated_at",
        ]
        extra_kwargs = {
            # Optional so self-service users can omit it; the viewset assigns
            # the linked employee automatically in perform_create.
            "employee": {"required": False},
        }

    def validate(self, attrs):
        start = attrs.get("start_date")
        end = attrs.get("end_date")
        instance = getattr(self, "instance", None)
        if instance:
            start = start or instance.start_date
            end = end or instance.end_date
        if start and end and end < start:
            raise serializers.ValidationError(
                {"end_date": "End date cannot be before the start date."}
            )

        if start and end:
            holidays = Holiday.objects.filter(
                date__gte=start, date__lte=end
            ).values_list("date", flat=True)
            work_days = working_days_between(start, end, holiday_dates=holidays)
            if work_days == 0:
                raise serializers.ValidationError(
                    {
                        "non_field_errors": [
                            "The selected date range contains 0 working days (falls entirely on weekends or company holidays)."
                        ]
                    }
                )

        employee = attrs.get("employee")
        if not employee and instance:
            employee = instance.employee
        if not employee:
            request = self.context.get("request")
            if request:
                raw_emp = (
                    getattr(request, "data", {}).get("employee")
                    if hasattr(request, "data")
                    else None
                )
                if raw_emp:
                    with contextlib.suppress(Employee.DoesNotExist, ValueError):
                        employee = Employee.objects.get(id=raw_emp)
                if not employee and hasattr(request, "user"):
                    profile = getattr(request.user, "profile", None)
                    employee = profile.employee if profile else None

        if employee and start and end:
            overlap_qs = LeaveRequest.objects.filter(
                employee=employee,
                status__in=["PENDING", "APPROVED"],
                start_date__lte=end,
                end_date__gte=start,
            )
            if instance:
                overlap_qs = overlap_qs.exclude(pk=instance.pk)
            if overlap_qs.exists():
                raise serializers.ValidationError(
                    {
                        "non_field_errors": [
                            "You already have an active leave request overlapping these dates."
                        ]
                    }
                )

        return attrs


class AttendanceRecordSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name", read_only=True)
    employee_id_code = serializers.CharField(
        source="employee.employee_id", read_only=True
    )
    shift_name = serializers.CharField(source="shift.name", read_only=True)
    shift_code = serializers.CharField(source="shift.code", read_only=True)
    shift_color = serializers.CharField(source="shift.color", read_only=True)
    work_hours = serializers.ReadOnlyField()

    class Meta:
        model = AttendanceRecord
        fields = [
            "id",
            "employee",
            "employee_name",
            "employee_id_code",
            "shift",
            "shift_name",
            "shift_code",
            "shift_color",
            "date",
            "status",
            "check_in",
            "check_out",
            "punch_in_latitude",
            "punch_in_longitude",
            "punch_in_ip",
            "is_geofence_verified",
            "is_flagged",
            "flag_reason",
            "work_hours",
            "notes",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "work_hours",
            "is_geofence_verified",
            "is_flagged",
            "flag_reason",
            "created_at",
            "updated_at",
        ]

    def validate(self, attrs):
        check_in = attrs.get("check_in")
        check_out = attrs.get("check_out")
        instance = getattr(self, "instance", None)
        if instance:
            check_in = check_in or instance.check_in
            check_out = check_out or instance.check_out
        if check_in and check_out and check_out <= check_in:
            raise serializers.ValidationError(
                {"check_out": "Check-out must be after check-in."}
            )
        return attrs


class PerformanceReviewSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name", read_only=True)
    employee_id_code = serializers.CharField(
        source="employee.employee_id", read_only=True
    )
    department_name = serializers.CharField(
        source="employee.department.name", read_only=True
    )
    position = serializers.CharField(source="employee.position", read_only=True)
    reviewer_username = serializers.CharField(
        source="reviewer.username", read_only=True
    )
    overall_rating = serializers.ReadOnlyField()
    rating_label = serializers.ReadOnlyField()

    class Meta:
        model = PerformanceReview
        fields = [
            "id",
            "employee",
            "employee_name",
            "employee_id_code",
            "department_name",
            "position",
            "reviewer",
            "reviewer_username",
            "review_period",
            "review_date",
            "productivity",
            "quality",
            "teamwork",
            "communication",
            "leadership",
            "overall_rating",
            "rating_label",
            "strengths",
            "areas_for_improvement",
            "goals",
            "status",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "overall_rating",
            "rating_label",
            "reviewer_username",
            "created_at",
            "updated_at",
        ]

    def validate(self, attrs):
        """Reviewer is set automatically on completion unless provided."""
        return attrs


class PayslipSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name", read_only=True)
    employee_id_code = serializers.CharField(
        source="employee.employee_id", read_only=True
    )
    department_name = serializers.CharField(
        source="employee.department.name", read_only=True
    )
    position = serializers.CharField(source="employee.position", read_only=True)
    gross_pay = serializers.ReadOnlyField()
    total_deductions = serializers.ReadOnlyField()
    period_label = serializers.ReadOnlyField()

    class Meta:
        model = Payslip
        fields = [
            "id",
            "employee",
            "employee_name",
            "employee_id_code",
            "department_name",
            "position",
            "period_year",
            "period_month",
            "period_label",
            "basic_salary",
            "allowances",
            "bonus",
            "overtime_pay",
            "tax_deduction",
            "other_deductions",
            "gross_pay",
            "total_deductions",
            "net_pay",
            "currency",
            "notes",
            "generated_at",
        ]
        read_only_fields = [
            "id",
            "gross_pay",
            "total_deductions",
            "net_pay",
            "generated_at",
        ]


class ShiftSerializer(serializers.ModelSerializer):
    department_name = serializers.CharField(source="department.name", read_only=True)
    assigned_count = serializers.SerializerMethodField()

    class Meta:
        model = Shift
        fields = [
            "id",
            "name",
            "code",
            "start_time",
            "end_time",
            "grace_period_minutes",
            "department",
            "department_name",
            "is_default",
            "color",
            "description",
            "assigned_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "assigned_count", "created_at", "updated_at"]

    def get_assigned_count(self, obj):
        return obj.assignments.filter(is_active=True).count()


class ShiftAssignmentSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name", read_only=True)
    employee_id_code = serializers.CharField(
        source="employee.employee_id", read_only=True
    )
    shift_name = serializers.CharField(source="shift.name", read_only=True)
    shift_code = serializers.CharField(source="shift.code", read_only=True)
    shift_color = serializers.CharField(source="shift.color", read_only=True)
    shift_start_time = serializers.TimeField(source="shift.start_time", read_only=True)
    shift_end_time = serializers.TimeField(source="shift.end_time", read_only=True)

    class Meta:
        model = ShiftAssignment
        fields = [
            "id",
            "employee",
            "employee_name",
            "employee_id_code",
            "shift",
            "shift_name",
            "shift_code",
            "shift_color",
            "shift_start_time",
            "shift_end_time",
            "start_date",
            "end_date",
            "is_active",
            "notes",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class OfficeLocationSerializer(serializers.ModelSerializer):
    class Meta:
        model = OfficeLocation
        fields = [
            "id",
            "name",
            "address",
            "latitude",
            "longitude",
            "radius_meters",
            "allowed_ip_ranges",
            "is_active",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class OvertimeRecordSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name", read_only=True)
    employee_id_code = serializers.CharField(
        source="employee.employee_id", read_only=True
    )
    approved_by_username = serializers.CharField(
        source="approved_by.username", read_only=True
    )
    compensation_type_display = serializers.CharField(
        source="get_compensation_type_display", read_only=True
    )
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = OvertimeRecord
        fields = [
            "id",
            "employee",
            "employee_name",
            "employee_id_code",
            "attendance_record",
            "date",
            "hours",
            "rate_multiplier",
            "compensation_type",
            "compensation_type_display",
            "status",
            "status_display",
            "reason",
            "approved_by",
            "approved_by_username",
            "approved_at",
            "is_processed",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "approved_by",
            "approved_by_username",
            "approved_at",
            "is_processed",
            "created_at",
            "updated_at",
        ]


# ---------------------------------------------------------------------------
# Employee Lifecycle (Onboarding & Offboarding) Serializers
# ---------------------------------------------------------------------------

ALLOWED_LIFECYCLE_ATTACHMENT_EXTS = {
    "pdf",
    "png",
    "jpg",
    "jpeg",
    "doc",
    "docx",
    "xls",
    "xlsx",
}


class WorkflowTemplateTaskSerializer(serializers.ModelSerializer):
    class Meta:
        model = WorkflowTemplateTask
        fields = [
            "id",
            "title",
            "description",
            "default_assignee_role",
            "priority",
            "due_days_offset",
            "is_mandatory",
            "requires_approval",
            "order",
        ]
        read_only_fields = ["id"]


class WorkflowTemplateSerializer(serializers.ModelSerializer):
    tasks = WorkflowTemplateTaskSerializer(many=True, required=False)
    department_name = serializers.CharField(
        source="department.name", read_only=True, default=None
    )
    created_by_username = serializers.CharField(
        source="created_by.username", read_only=True, default=None
    )
    workflow_type_display = serializers.CharField(
        source="get_workflow_type_display", read_only=True
    )

    class Meta:
        model = WorkflowTemplate
        fields = [
            "id",
            "name",
            "workflow_type",
            "workflow_type_display",
            "department",
            "department_name",
            "job_role",
            "description",
            "is_active",
            "is_default",
            "created_by",
            "created_by_username",
            "tasks",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "created_by",
            "created_by_username",
            "created_at",
            "updated_at",
        ]

    def create(self, validated_data):
        tasks_data = validated_data.pop("tasks", [])
        template = WorkflowTemplate.objects.create(**validated_data)
        for idx, task_data in enumerate(tasks_data, start=1):
            WorkflowTemplateTask.objects.create(
                template=template,
                order=task_data.pop("order", idx) or idx,
                **task_data,
            )
        return template

    def update(self, instance, validated_data):
        tasks_data = validated_data.pop("tasks", None)
        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        instance.save()
        if tasks_data is not None:
            instance.tasks.all().delete()
            for idx, task_data in enumerate(tasks_data, start=1):
                WorkflowTemplateTask.objects.create(
                    template=instance,
                    order=task_data.pop("order", idx) or idx,
                    **task_data,
                )
        return instance


class WorkflowAttachmentSerializer(serializers.ModelSerializer):
    uploaded_by_username = serializers.CharField(
        source="uploaded_by.username", read_only=True, default=None
    )
    file_name = serializers.CharField(source="file.name", read_only=True)
    file_size = serializers.SerializerMethodField()
    file_url = serializers.SerializerMethodField()

    class Meta:
        model = WorkflowAttachment
        fields = [
            "id",
            "task",
            "file",
            "file_name",
            "file_size",
            "file_url",
            "uploaded_by",
            "uploaded_by_username",
            "uploaded_at",
            "description",
        ]
        read_only_fields = [
            "id",
            "file_name",
            "file_size",
            "file_url",
            "uploaded_by",
            "uploaded_by_username",
            "uploaded_at",
        ]

    def get_file_size(self, obj):
        try:
            return obj.file.size
        except (ValueError, OSError):
            return 0

    def get_file_url(self, obj):
        try:
            if obj.file:
                return f"/api/lifecycle-attachments/{obj.id}/download/"
            return None
        except ValueError:
            return None

    def validate_file(self, value):
        max_bytes = 10 * 1024 * 1024
        ext = value.name.rsplit(".", 1)[-1].lower() if "." in value.name else ""
        if ext not in ALLOWED_LIFECYCLE_ATTACHMENT_EXTS:
            raise serializers.ValidationError(
                f'Unsupported file type ".{ext}". Allowed: '
                f"{', '.join(sorted(ALLOWED_LIFECYCLE_ATTACHMENT_EXTS))}."
            )
        if value.size > max_bytes:
            raise serializers.ValidationError("File exceeds the 10 MB limit.")
        return value


class WorkflowTaskSerializer(serializers.ModelSerializer):
    assigned_to_username = serializers.CharField(
        source="assigned_to.username", read_only=True, default=None
    )
    assigned_to_name = serializers.SerializerMethodField()
    approved_by_username = serializers.CharField(
        source="approved_by.username", read_only=True, default=None
    )
    completed_by_username = serializers.CharField(
        source="completed_by.username", read_only=True, default=None
    )
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    priority_display = serializers.CharField(
        source="get_priority_display", read_only=True
    )
    is_overdue = serializers.BooleanField(read_only=True)
    employee_id = serializers.IntegerField(
        source="workflow.employee_id", read_only=True
    )
    employee_name = serializers.CharField(
        source="workflow.employee.full_name", read_only=True
    )
    workflow_type = serializers.CharField(
        source="workflow.workflow_type", read_only=True
    )
    attachments = WorkflowAttachmentSerializer(many=True, read_only=True)

    class Meta:
        model = WorkflowTask
        fields = [
            "id",
            "workflow",
            "workflow_type",
            "employee_id",
            "employee_name",
            "title",
            "description",
            "assigned_to",
            "assigned_to_username",
            "assigned_to_name",
            "assigned_role",
            "status",
            "status_display",
            "priority",
            "priority_display",
            "due_date",
            "is_overdue",
            "is_mandatory",
            "requires_approval",
            "approved_by",
            "approved_by_username",
            "approved_at",
            "completed_by",
            "completed_by_username",
            "completed_at",
            "completion_notes",
            "order",
            "attachments",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "approved_by",
            "approved_by_username",
            "approved_at",
            "completed_by",
            "completed_by_username",
            "completed_at",
            "created_at",
            "updated_at",
        ]

    def get_assigned_to_name(self, obj):
        if not obj.assigned_to:
            return None
        full = obj.assigned_to.get_full_name()
        return full if full else obj.assigned_to.username


class WorkflowAuditLogSerializer(serializers.ModelSerializer):
    actor_username = serializers.CharField(
        source="actor.username", read_only=True, default=None
    )
    previous_assignee_username = serializers.CharField(
        source="previous_assignee.username", read_only=True, default=None
    )
    new_assignee_username = serializers.CharField(
        source="new_assignee.username", read_only=True, default=None
    )
    task_title = serializers.CharField(
        source="task.title", read_only=True, default=None
    )

    class Meta:
        model = WorkflowAuditLog
        fields = [
            "id",
            "workflow",
            "task",
            "task_title",
            "actor",
            "actor_username",
            "action",
            "previous_status",
            "new_status",
            "previous_assignee",
            "previous_assignee_username",
            "new_assignee",
            "new_assignee_username",
            "details",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "workflow",
            "task",
            "task_title",
            "actor",
            "actor_username",
            "action",
            "previous_status",
            "new_status",
            "previous_assignee",
            "previous_assignee_username",
            "new_assignee",
            "new_assignee_username",
            "details",
            "created_at",
        ]


class LifecycleWorkflowSerializer(serializers.ModelSerializer):
    employee_name = serializers.CharField(source="employee.full_name", read_only=True)
    employee_id_code = serializers.CharField(
        source="employee.employee_id", read_only=True
    )
    employee_email = serializers.EmailField(source="employee.email", read_only=True)
    employee_position = serializers.CharField(
        source="employee.position", read_only=True
    )
    employee_is_active = serializers.BooleanField(
        source="employee.is_active", read_only=True
    )
    department_id = serializers.IntegerField(
        source="employee.department_id", read_only=True, default=None
    )
    department_name = serializers.CharField(
        source="employee.department.name", read_only=True, default=None
    )
    manager_name = serializers.CharField(
        source="employee.manager.full_name", read_only=True, default=None
    )
    template_name = serializers.CharField(
        source="template.name", read_only=True, default=None
    )
    initiated_by_username = serializers.CharField(
        source="initiated_by.username", read_only=True, default=None
    )
    approved_by_username = serializers.CharField(
        source="approved_by.username", read_only=True, default=None
    )
    cancelled_by_username = serializers.CharField(
        source="cancelled_by.username", read_only=True, default=None
    )
    account_deactivated_by_username = serializers.CharField(
        source="account_deactivated_by.username", read_only=True, default=None
    )
    workflow_type_display = serializers.CharField(
        source="get_workflow_type_display", read_only=True
    )
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    total_tasks = serializers.IntegerField(read_only=True)
    completed_tasks = serializers.IntegerField(read_only=True)
    pending_tasks = serializers.IntegerField(read_only=True)
    overdue_tasks = serializers.IntegerField(read_only=True)
    completion_percentage = serializers.IntegerField(read_only=True)

    class Meta:
        model = LifecycleWorkflow
        fields = [
            "id",
            "employee",
            "employee_name",
            "employee_id_code",
            "employee_email",
            "employee_position",
            "employee_is_active",
            "department_id",
            "department_name",
            "manager_name",
            "workflow_type",
            "workflow_type_display",
            "template",
            "template_name",
            "status",
            "status_display",
            "start_date",
            "target_completion_date",
            "last_working_day",
            "completed_at",
            "initiated_by",
            "initiated_by_username",
            "approved_by",
            "approved_by_username",
            "approved_at",
            "cancelled_by",
            "cancelled_by_username",
            "cancelled_at",
            "reason",
            "notes",
            "account_deactivated",
            "account_deactivated_at",
            "account_deactivated_by",
            "account_deactivated_by_username",
            "total_tasks",
            "completed_tasks",
            "pending_tasks",
            "overdue_tasks",
            "completion_percentage",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "completed_at",
            "initiated_by",
            "approved_by",
            "approved_at",
            "cancelled_by",
            "cancelled_at",
            "account_deactivated",
            "account_deactivated_at",
            "account_deactivated_by",
            "created_at",
            "updated_at",
        ]


class LifecycleWorkflowDetailSerializer(LifecycleWorkflowSerializer):
    tasks = WorkflowTaskSerializer(many=True, read_only=True)
    audit_logs = WorkflowAuditLogSerializer(many=True, read_only=True)

    class Meta(LifecycleWorkflowSerializer.Meta):
        fields = LifecycleWorkflowSerializer.Meta.fields + ["tasks", "audit_logs"]


class InitiateOnboardingSerializer(serializers.Serializer):
    employee = serializers.PrimaryKeyRelatedField(queryset=Employee.objects.all())
    template = serializers.PrimaryKeyRelatedField(
        queryset=WorkflowTemplate.objects.all(), required=False, allow_null=True
    )
    start_date = serializers.DateField(required=False, allow_null=True)
    target_completion_date = serializers.DateField(required=False, allow_null=True)
    reason = serializers.CharField(max_length=255, required=False, allow_blank=True)
    notes = serializers.CharField(required=False, allow_blank=True)


class InitiateOffboardingSerializer(serializers.Serializer):
    employee = serializers.PrimaryKeyRelatedField(queryset=Employee.objects.all())
    reason = serializers.CharField(max_length=255)
    last_working_day = serializers.DateField()
    template = serializers.PrimaryKeyRelatedField(
        queryset=WorkflowTemplate.objects.all(), required=False, allow_null=True
    )
    start_date = serializers.DateField(required=False, allow_null=True)
    target_completion_date = serializers.DateField(required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True)
