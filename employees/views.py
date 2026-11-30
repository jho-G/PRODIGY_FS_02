import os

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Avg, Count, DecimalField, Max, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.http import FileResponse, Http404, HttpResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django_ratelimit.decorators import ratelimit
from rest_framework import filters, permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import RefreshToken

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
    WorkflowTask,
    WorkflowTemplate,
)
from .notifications import (
    notify_document_uploaded,
    notify_leave_decision,
    notify_leave_submitted,
    notify_payslip_generated,
    notify_review_completed,
)
from .permissions import (
    ROLE_EMPLOYEE,
    ROLE_MANAGER,
    IsAuthenticatedReadOnlyOrHROrAdmin,
    IsAuthenticatedReadOnlyOrStaff,
    IsHROrAdmin,
    IsManagerOrAbove,
    get_role,
    is_admin,
    is_direct_manager,
    is_hr_or_above,
    is_manager_or_above,
)
from .serializers import (
    AttendanceRecordSerializer,
    DepartmentSerializer,
    EmployeeDocumentSerializer,
    EmployeeSerializer,
    EmploymentEventSerializer,
    HolidaySerializer,
    InitiateOffboardingSerializer,
    InitiateOnboardingSerializer,
    LeaveRequestSerializer,
    LifecycleWorkflowDetailSerializer,
    LifecycleWorkflowSerializer,
    LoginSerializer,
    NotificationSerializer,
    OfficeLocationSerializer,
    OvertimeRecordSerializer,
    PayslipSerializer,
    PerformanceReviewSerializer,
    ShiftAssignmentSerializer,
    ShiftSerializer,
    UserSerializer,
    WorkflowAttachmentSerializer,
    WorkflowAuditLogSerializer,
    WorkflowTaskSerializer,
    WorkflowTemplateSerializer,
)
from .services.lifecycle import (
    approve_task as lifecycle_approve_task,
)
from .services.lifecycle import (
    assign_task as lifecycle_assign_task,
)
from .services.lifecycle import (
    cancel_workflow as lifecycle_cancel_workflow,
)
from .services.lifecycle import (
    check_task_deadlines,
    get_offboarding_hr_summary,
    initiate_offboarding,
    initiate_onboarding,
    record_audit,
)
from .services.lifecycle import (
    complete_workflow as lifecycle_complete_workflow,
)
from .services.lifecycle import (
    deactivate_employee_account as lifecycle_deactivate_account,
)
from .services.lifecycle import (
    update_task_status as lifecycle_update_task_status,
)


class EMSRefreshToken(RefreshToken):
    """
    Custom JWT refresh token that embeds EMS-specific claims in the access token.

    Adding role, username, and employee_id directly to the access token payload
    lets the frontend read these fields by decoding the JWT locally, avoiding an
    extra round-trip to /api/auth/user/ on every page load.
    """

    @classmethod
    def for_user(cls, user):
        token = super().for_user(user)

        # Embed role using get_role (returns 'ADMIN' for superusers even without a profile)
        profile = getattr(user, "profile", None)
        token["role"] = get_role(user)
        token["username"] = user.username
        token["email"] = user.email
        token["full_name"] = (
            f"{user.first_name} {user.last_name}".strip() or user.username
        )
        # Employee record ID (null for pure admin/HR accounts without an employee record)
        token["employee_id"] = profile.employee_id if profile else None

        return token


def get_client_ip(group, request):
    """
    Extract the real client IP behind reverse proxies (Nginx/ALB/Cloudflare).
    Prefers HTTP_X_REAL_IP set explicitly by the trusted reverse proxy,
    then parses HTTP_X_FORWARDED_FOR safely (using the last client IP appended
    by the proxy), and falls back to REMOTE_ADDR.
    """
    x_real_ip = request.META.get("HTTP_X_REAL_IP")
    if x_real_ip and x_real_ip.strip():
        return x_real_ip.strip()

    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        parts = [ip.strip() for ip in x_forwarded_for.split(",") if ip.strip()]
        if parts:
            return parts[-1]

    return request.META.get("REMOTE_ADDR", "127.0.0.1")


class LoginAPIView(APIView):
    """
    User login endpoint.
    Returns a JWT access token (short-lived) and a refresh token (long-lived).
    Rate-limited to 5 POST requests per minute per client IP to prevent brute-force.
    Properly handles X-Forwarded-For when running behind Nginx / load balancers.
    """

    permission_classes = [permissions.AllowAny]

    @method_decorator(
        ratelimit(key=get_client_ip, rate="5/m", method="POST", block=True),
        name="dispatch",
    )
    def post(self, request):
        serializer = LoginSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]

        # Generate JWT token pair with embedded EMS claims (role, username, employee_id)
        refresh = EMSRefreshToken.for_user(user)
        access = refresh.access_token

        return Response(
            {
                "access": str(access),
                "refresh": str(refresh),
                "user": UserSerializer(user).data,
                "message": "Login successful.",
            },
            status=status.HTTP_200_OK,
        )


class MeAPIView(APIView):
    """
    Employee self-service: the logged-in user's own profile, leave history,
    leave balance, payslips, reviews, documents, and employment timeline.
    """

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        profile = getattr(request.user, "profile", None)
        employee = profile.employee if profile else None
        if not employee:
            return Response(
                {"detail": "No employee record is linked to this account."},
                status=status.HTTP_404_NOT_FOUND,
            )

        leave_requests = employee.leave_requests.all()[:20]
        payslips = employee.payslips.all()[:12]
        reviews = employee.performance_reviews.all()[:10]
        documents = employee.documents.all()[:20]
        events = employee.employment_events.all()[:20]

        return Response(
            {
                "employee": EmployeeSerializer(employee).data,
                "leave_balance": {
                    "entitlement": employee.annual_leave_days,
                    "used": employee.annual_leave_used(),
                    "remaining": employee.annual_leave_remaining,
                },
                "leave_requests": LeaveRequestSerializer(
                    leave_requests, many=True
                ).data,
                "payslips": PayslipSerializer(payslips, many=True).data,
                "reviews": PerformanceReviewSerializer(reviews, many=True).data,
                "documents": EmployeeDocumentSerializer(documents, many=True).data,
                "employment_history": EmploymentEventSerializer(events, many=True).data,
                "manager": (
                    {
                        "id": employee.manager.id,
                        "name": employee.manager.full_name,
                        "position": employee.manager.position,
                    }
                    if employee.manager
                    else None
                ),
            }
        )


class NotificationViewSet(viewsets.ReadOnlyModelViewSet):
    """
    In-app notifications for the logged-in user: list, unread count,
    mark one as read, and mark all as read.
    """

    serializer_class = NotificationSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["created_at", "is_read"]
    ordering = ["-created_at"]

    def get_queryset(self):
        return Notification.objects.filter(recipient=self.request.user)

    @action(detail=False, methods=["get"])
    def unread_count(self, request):
        count = self.get_queryset().filter(is_read=False).count()
        return Response({"unread": count})

    @action(detail=True, methods=["post"])
    def mark_read(self, request, pk=None):
        notification = self.get_object()
        notification.is_read = True
        notification.save(update_fields=["is_read"])
        return Response(NotificationSerializer(notification).data)

    @action(detail=False, methods=["post"])
    def mark_all_read(self, request):
        updated = self.get_queryset().filter(is_read=False).update(is_read=True)
        return Response({"marked": updated})


class LogoutAPIView(APIView):
    """
    User logout endpoint.
    Expects the client to send the refresh token in the request body.
    The refresh token is blacklisted, preventing any further token refreshes.
    The client must also discard the stored access token.
    """

    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        refresh_token = request.data.get("refresh")
        if not refresh_token:
            return Response(
                {"detail": "Refresh token is required for logout."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            token = RefreshToken(refresh_token)
            token.blacklist()
        except TokenError as e:
            return Response(
                {"detail": str(e)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            {"message": "Logged out successfully."}, status=status.HTTP_200_OK
        )


class CurrentUserAPIView(APIView):
    """
    Retrieve authenticated user details.
    """

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        return Response(UserSerializer(request.user).data)


class DepartmentViewSet(viewsets.ModelViewSet):
    """
    CRUD ViewSet for Departments.
    Reads: any authenticated user. Writes: manager+. Deletes: HR/admin only.
    """

    queryset = Department.objects.all().order_by("name")
    serializer_class = DepartmentSerializer
    permission_classes = [IsAuthenticatedReadOnlyOrStaff]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "description"]
    ordering_fields = ["name", "id"]

    @action(detail=False, methods=["get"], url_path="export")
    def export(self, request):
        """Export departmental summary report as CSV or Excel."""
        from employees.services.export_service import export_dataset_response

        fmt = request.query_params.get("format", "csv")
        departments = self.get_queryset().annotate(
            emp_count=Count("employee", filter=Q(employee__is_active=True)),
            total_salary=Sum("employee__salary", filter=Q(employee__is_active=True)),
            avg_salary=Avg("employee__salary", filter=Q(employee__is_active=True)),
        )
        headers = [
            "Department ID",
            "Department Name",
            "Active Employees",
            "Total Annual Payroll",
            "Average Annual Salary",
            "Description",
        ]
        rows = [
            [
                d.id,
                d.name,
                d.emp_count,
                float(d.total_salary or 0),
                float(round(d.avg_salary or 0, 2)),
                d.description or "",
            ]
            for d in departments
        ]
        return export_dataset_response(
            headers=headers,
            rows=rows,
            filename_prefix="department_headcount",
            export_format=fmt,
            sheet_title="Departments",
        )


class HolidayViewSet(viewsets.ModelViewSet):
    """
    CRUD ViewSet for company holidays.
    Reads: any authenticated user. Writes: HR/admin only.
    """

    queryset = Holiday.objects.all().order_by("date")
    serializer_class = HolidaySerializer
    permission_classes = [IsAuthenticatedReadOnlyOrHROrAdmin]
    filter_backends = [filters.OrderingFilter, filters.SearchFilter]
    search_fields = ["name", "description"]
    ordering_fields = ["date", "name"]

    @action(detail=False, methods=["get"])
    def upcoming(self, request):
        """List the next N holidays from today (default 5)."""
        from datetime import date as dt_date

        try:
            limit = int(request.query_params.get("limit", 5))
        except (TypeError, ValueError):
            limit = 5
        limit = max(1, min(limit, 50))
        today = dt_date.today()
        holidays = self.get_queryset().filter(date__gte=today)[:limit]
        return Response(HolidaySerializer(holidays, many=True).data)


def _filtered_employees(request):
    """Shared employee queryset filtering for list + export endpoints."""
    queryset = Employee.objects.select_related("department", "created_by").all()

    department = request.query_params.get("department")
    if department:
        queryset = queryset.filter(department_id=department)

    employment_status = request.query_params.get("employment_status")
    if employment_status:
        queryset = queryset.filter(employment_status=employment_status)

    # Salary range filters
    min_salary = request.query_params.get("min_salary")
    if min_salary:
        queryset = queryset.filter(salary__gte=min_salary)
    max_salary = request.query_params.get("max_salary")
    if max_salary:
        queryset = queryset.filter(salary__lte=max_salary)

    # Experience filters (effective = prior + service)
    min_experience = request.query_params.get("min_experience")
    if min_experience:
        try:
            years = int(min_experience)
            today = timezone.now().date()
            cutoff = today.replace(year=today.year - years)
            queryset = queryset.filter(hire_date__lte=cutoff)
        except (ValueError, TypeError):
            pass

    search = request.query_params.get("search")
    if search:
        queryset = queryset.filter(
            Q(first_name__icontains=search)
            | Q(last_name__icontains=search)
            | Q(employee_id__icontains=search)
            | Q(email__icontains=search)
            | Q(position__icontains=search)
        )

    show_all = request.query_params.get("all", "").lower() == "true"
    is_active_param = request.query_params.get("is_active")

    if not show_all:
        if is_active_param is not None:
            queryset = queryset.filter(is_active=is_active_param.lower() == "true")
        else:
            queryset = queryset.filter(is_active=True)

    ordering = request.query_params.get("ordering")
    allowed_orderings = {
        "salary",
        "-salary",
        "salary_monthly",
        "-salary_monthly",
        "hire_date",
        "-hire_date",
        "created_at",
        "-created_at",
        "first_name",
        "-first_name",
        "last_name",
        "-last_name",
        "employee_id",
        "-employee_id",
    }
    if ordering in allowed_orderings:
        queryset = queryset.order_by(ordering)
    else:
        queryset = queryset.order_by("-created_at")

    return queryset


class EmployeeViewSet(viewsets.ModelViewSet):
    """
    CRUD ViewSet for Employees with search, filtering, soft-delete, statistics,
    payroll metrics, and CSV export.
    Reads: any authenticated user (company directory).
    Writes: manager+. Deletes: HR/admin only.
    """

    serializer_class = EmployeeSerializer
    permission_classes = [IsAuthenticatedReadOnlyOrStaff]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = [
        "first_name",
        "last_name",
        "hire_date",
        "salary",
        "created_at",
        "employee_id",
    ]
    ordering = ["-created_at"]

    def get_queryset(self):
        if self.action == "restore":
            # Soft-deleted employees are hidden by the default is_active filter,
            # so bypass it when locating a record to restore.
            return Employee.objects.select_related("department", "created_by").all()
        return _filtered_employees(self.request)

    def perform_create(self, serializer):
        employee = serializer.save(created_by=self.request.user)
        # Seed the employment history timeline with the hire event
        EmploymentEvent.objects.create(
            employee=employee,
            event_type="HIRED",
            effective_date=employee.hire_date,
            new_department=employee.department,
            new_position=employee.position,
            new_salary=employee.salary,
            notes=f"Joined as {employee.position}.",
            created_by=self.request.user,
        )

    def perform_update(self, serializer):
        """Persist changes and record promotion/transfer/salary events."""
        original = Employee.objects.get(pk=serializer.instance.pk)
        employee = serializer.save()
        events = []

        if original.department_id != employee.department_id:
            events.append(
                EmploymentEvent(
                    employee=employee,
                    event_type="TRANSFER",
                    previous_department=original.department,
                    new_department=employee.department,
                    notes=(
                        f"Moved from {original.department.name if original.department else 'Unassigned'} "
                        f"to {employee.department.name if employee.department else 'Unassigned'}."
                    ),
                    created_by=self.request.user,
                )
            )

        if original.position != employee.position:
            events.append(
                EmploymentEvent(
                    employee=employee,
                    event_type="PROMOTION",
                    previous_position=original.position,
                    new_position=employee.position,
                    notes=f"{original.position} → {employee.position}.",
                    created_by=self.request.user,
                )
            )

        if original.salary != employee.salary:
            events.append(
                EmploymentEvent(
                    employee=employee,
                    event_type="SALARY_CHANGE",
                    previous_salary=original.salary,
                    new_salary=employee.salary,
                    notes=f"Annual salary changed from {original.salary} to {employee.salary}.",
                    created_by=self.request.user,
                )
            )

        EmploymentEvent.objects.bulk_create(events)

    def perform_destroy(self, instance):
        hard_delete = self.request.query_params.get("hard", "").lower() == "true"
        if hard_delete:
            instance.delete()
        else:
            # Soft delete by deactivating, recording the exit on the timeline
            instance.is_active = False
            instance.save()
            EmploymentEvent.objects.create(
                employee=instance,
                event_type="EXIT",
                notes="Deactivated (soft-deleted) in the system.",
                created_by=self.request.user,
            )

    @action(detail=True, methods=["post"])
    def restore(self, request, pk=None):
        """Restore a soft-deleted employee."""
        employee = self.get_object()
        employee.is_active = True
        employee.save()
        return Response(
            {
                "message": f"Employee {employee.full_name} restored successfully.",
                "employee": EmployeeSerializer(employee).data,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["get"], url_path="export")
    def export(self, request):
        """Export the current (filtered) employee directory as a CSV file."""
        import csv

        employees = _filtered_employees(request).order_by("employee_id")

        response = HttpResponse(content_type="text/csv")
        filename = f"employees_{timezone.now().strftime('%Y%m%d_%H%M%S')}.csv"
        response["Content-Disposition"] = f'attachment; filename="{filename}"'

        writer = csv.writer(response)
        header = [
            "Employee ID",
            "First Name",
            "Last Name",
            "Email",
            "Phone",
            "Department",
            "Position",
            "Employment Status",
            "Annual Salary",
            "Monthly Salary",
            "Currency",
            "Total Experience (years)",
            "Years of Service",
            "Hire Date",
            "Annual Leave Days",
            "Active",
        ]
        writer.writerow(header)

        for emp in employees:
            writer.writerow(
                [
                    emp.employee_id,
                    emp.first_name,
                    emp.last_name,
                    emp.email,
                    emp.phone_number,
                    emp.department.name if emp.department else "",
                    emp.position,
                    emp.get_employment_status_display(),
                    emp.salary,
                    emp.salary_monthly,
                    emp.currency,
                    emp.effective_experience_years,
                    emp.years_of_service,
                    emp.hire_date,
                    emp.annual_leave_days,
                    "Yes" if emp.is_active else "No",
                ]
            )

        return response

    @action(detail=False, methods=["get"])
    def stats(self, request):
        """Aggregate statistical metrics for dashboard presentation."""
        money_field = DecimalField(max_digits=12, decimal_places=2)

        total_employees = Employee.objects.count()
        active_qs = Employee.objects.filter(is_active=True)
        active_employees = active_qs.count()
        inactive_employees = total_employees - active_employees
        departments_count = Department.objects.count()

        payroll_agg = active_qs.aggregate(
            total_monthly=Coalesce(
                Sum("salary_monthly"), Value(0), output_field=money_field
            ),
            total_annual=Coalesce(Sum("salary"), Value(0), output_field=money_field),
            avg_monthly=Coalesce(
                Avg("salary_monthly"), Value(0), output_field=money_field
            ),
            max_monthly=Coalesce(
                Max("salary_monthly"), Value(0), output_field=money_field
            ),
        )
        highest_paid = active_qs.order_by("-salary_monthly").first()
        avg_service = 0
        for emp in active_qs:
            avg_service += emp.years_of_service
        if active_employees:
            avg_service = round(avg_service / active_employees, 1)

        # Breakdown by department (headcount + payroll)
        dept_breakdown = Department.objects.annotate(
            active_count=Count("employee", filter=Q(employee__is_active=True)),
            monthly_payroll=Coalesce(
                Sum("employee__salary_monthly", filter=Q(employee__is_active=True)),
                Value(0),
                output_field=money_field,
            ),
        ).values("id", "name", "active_count", "monthly_payroll")

        # Breakdown by employment status
        status_breakdown = {
            "FT": active_qs.filter(employment_status="FT").count(),
            "PT": active_qs.filter(employment_status="PT").count(),
            "CT": active_qs.filter(employment_status="CT").count(),
            "IN": active_qs.filter(employment_status="IN").count(),
        }

        return Response(
            {
                "total_employees": total_employees,
                "active_employees": active_employees,
                "inactive_employees": inactive_employees,
                "departments_count": departments_count,
                "total_monthly_payroll": float(payroll_agg["total_monthly"] or 0),
                "total_annual_payroll": float(payroll_agg["total_annual"] or 0),
                "average_monthly_salary": float(payroll_agg["avg_monthly"] or 0),
                "highest_paid_employee": {
                    "name": highest_paid.full_name if highest_paid else None,
                    "position": highest_paid.position if highest_paid else None,
                    "monthly_salary": float(highest_paid.salary_monthly)
                    if highest_paid
                    else 0,
                },
                "average_years_of_service": avg_service,
                "department_breakdown": list(dept_breakdown),
                "status_breakdown": status_breakdown,
            },
            status=status.HTTP_200_OK,
        )


class EmploymentEventViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Read-only employment history timeline per employee. Seeded automatically
    from employee create/update/delete operations.
    """

    serializer_class = EmploymentEventSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["effective_date", "created_at", "event_type"]
    ordering = ["-effective_date", "-created_at"]

    def get_queryset(self):
        queryset = EmploymentEvent.objects.select_related(
            "employee", "previous_department", "new_department", "created_by"
        ).all()
        employee = self.request.query_params.get("employee")
        if employee:
            queryset = queryset.filter(employee_id=employee)
        event_type = self.request.query_params.get("event_type")
        if event_type:
            queryset = queryset.filter(event_type=event_type.upper())
        return queryset


class EmployeeDocumentViewSet(viewsets.ModelViewSet):
    """
    Upload and manage employee documents (contracts, IDs, certificates).
    Multipart uploads; HR/admin can manage all, employees can only manage their own.
    """

    serializer_class = EmployeeDocumentSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["uploaded_at", "title", "document_type"]
    ordering = ["-uploaded_at"]

    def _own_employee(self):
        profile = getattr(self.request.user, "profile", None)
        return profile.employee if profile else None

    def get_queryset(self):
        queryset = EmployeeDocument.objects.select_related(
            "employee", "uploaded_by"
        ).all()

        user = self.request.user
        if not is_hr_or_above(user):
            own_emp = self._own_employee()
            if not own_emp:
                return queryset.none()
            queryset = queryset.filter(employee=own_emp)

        employee = self.request.query_params.get("employee")
        if employee:
            queryset = queryset.filter(employee_id=employee)
        doc_type = self.request.query_params.get("document_type")
        if doc_type:
            queryset = queryset.filter(document_type=doc_type.upper())
        return queryset

    def perform_create(self, serializer):
        user = self.request.user
        target_employee = serializer.validated_data.get("employee")
        if not is_hr_or_above(user):
            own_emp = self._own_employee()
            if not own_emp or target_employee.id != own_emp.id:
                raise ValidationError(
                    {"employee": "You can only upload documents for yourself."}
                )
        document = serializer.save(uploaded_by=user)
        notify_document_uploaded(document)

    def perform_destroy(self, instance):
        user = self.request.user
        if not is_hr_or_above(user):
            own_emp = self._own_employee()
            if not own_emp or instance.employee_id != own_emp.id:
                raise PermissionDenied("You can only delete your own documents.")
        instance.delete()

    @action(detail=True, methods=["get"], url_path="download")
    def download(self, request, pk=None):
        """
        Securely stream an uploaded document with permission verification,
        nosniff MIME protection, and Content-Disposition header.
        """
        document = self.get_object()
        if not document.file:
            raise Http404("Document file not found.")

        filename = os.path.basename(document.file.name)
        response = FileResponse(
            document.file.open("rb"), as_attachment=False, filename=filename
        )
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Disposition"] = f'inline; filename="{filename}"'
        return response


class LeaveRequestViewSet(viewsets.ModelViewSet):
    """
    CRUD ViewSet for employee leave requests with approval workflow.

    Visibility: employees see their own requests; managers see their own plus
    their direct reports'; HR/admin see everything.
    Approval: HR/admin, or the employee's direct manager.
    """

    serializer_class = LeaveRequestSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = [
        "employee__first_name",
        "employee__last_name",
        "employee__employee_id",
        "reason",
    ]
    ordering_fields = ["start_date", "end_date", "created_at", "status"]
    ordering = ["-created_at"]

    def _own_employee(self):
        profile = getattr(self.request.user, "profile", None)
        return profile.employee if profile else None

    def get_queryset(self):
        queryset = LeaveRequest.objects.select_related(
            "employee", "employee__department", "reviewed_by"
        ).all()

        employee = self.request.query_params.get("employee")
        if employee:
            queryset = queryset.filter(employee_id=employee)

        status_param = self.request.query_params.get("status")
        if status_param:
            queryset = queryset.filter(status=status_param.upper())

        leave_type = self.request.query_params.get("leave_type")
        if leave_type:
            queryset = queryset.filter(leave_type=leave_type)

        # Role-based visibility scoping
        role = get_role(self.request.user)
        own_employee = self._own_employee()
        if role == ROLE_EMPLOYEE:
            queryset = (
                queryset.filter(employee=own_employee)
                if own_employee
                else queryset.none()
            )
        elif role == ROLE_MANAGER:
            if own_employee:
                queryset = queryset.filter(
                    Q(employee=own_employee) | Q(employee__manager=own_employee)
                )
            else:
                queryset = queryset.none()

        return queryset

    def _can_review(self, leave):
        """HR/admin can review anyone; managers only their direct reports."""
        user = self.request.user
        if is_hr_or_above(user):
            return True
        if get_role(user) == ROLE_MANAGER:
            own_employee = self._own_employee()
            return bool(own_employee and leave.employee.manager_id == own_employee.id)
        return False

    def _perform_review(self, leave, new_status):
        leave.status = new_status
        # Only manager-level reviewers are recorded as the decision maker
        if self._can_review(leave):
            leave.reviewed_by = self.request.user
            leave.reviewed_at = timezone.now()
        leave.save(update_fields=["status", "reviewed_by", "reviewed_at", "updated_at"])
        return leave

    def perform_create(self, serializer):
        """Auto-assign the employee for self-service requests, then notify."""
        employee_param = self.request.data.get("employee")
        role = get_role(self.request.user)
        own_employee = self._own_employee()

        if employee_param and role == ROLE_EMPLOYEE:
            if not own_employee or int(employee_param) != own_employee.id:
                raise ValidationError(
                    {"employee": "You can only submit leave requests for yourself."}
                )

        if not employee_param:
            if not own_employee:
                raise ValidationError(
                    {
                        "employee": "No employee record is linked to your account; "
                        "pass an explicit employee id."
                    }
                )
            leave = serializer.save(employee=own_employee)
        else:
            leave = serializer.save()
        notify_leave_submitted(leave)

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        """Approve a pending leave request (manager of the employee, HR, or admin)."""
        leave = self.get_object()
        if not self._can_review(leave):
            return Response(
                {"detail": "You can only approve leave for your direct reports."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if leave.status != "PENDING":
            return Response(
                {
                    "detail": f"Only pending requests can be approved (current: {leave.status})."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        # Enforce the employee's annual vacation entitlement before approving
        if leave.leave_type == "VL":
            employee = leave.employee
            already_used = employee.annual_leave_used()
            if leave.leave_days > employee.annual_leave_days - already_used:
                return Response(
                    {
                        "detail": (
                            f"Insufficient leave balance: {leave.leave_days} working days requested, "
                            f"{employee.annual_leave_days - already_used} of "
                            f"{employee.annual_leave_days} remaining."
                        )
                    },
                    status=status.HTTP_400_BAD_REQUEST,
                )

        leave = self._perform_review(leave, "APPROVED")
        notify_leave_decision(leave)
        return Response(LeaveRequestSerializer(leave).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"])
    def reject(self, request, pk=None):
        """Reject a pending leave request (manager of the employee, HR, or admin)."""
        leave = self.get_object()
        if not self._can_review(leave):
            return Response(
                {"detail": "You can only reject leave for your direct reports."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if leave.status != "PENDING":
            return Response(
                {
                    "detail": f"Only pending requests can be rejected (current: {leave.status})."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        leave = self._perform_review(leave, "REJECTED")
        notify_leave_decision(leave)
        return Response(LeaveRequestSerializer(leave).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """
        Cancel an approved leave request.
        Only uncommenced leaves (start_date > today) can be cancelled by employees or managers.
        Commenced or past leaves require HR or Admin authorization for retroactive adjustment.
        """
        leave = self.get_object()
        own_employee = self._own_employee()
        is_owner = own_employee and leave.employee_id == own_employee.id
        if not (is_owner or self._can_review(leave)):
            return Response(
                {
                    "detail": "You can only cancel your own leave or that of your direct reports."
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        if leave.status != "APPROVED":
            return Response(
                {
                    "detail": f"Only approved requests can be cancelled (current: {leave.status})."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        today = timezone.now().date()
        if leave.start_date <= today and not is_hr_or_above(request.user):
            return Response(
                {
                    "detail": "Leave requests that have already commenced or passed cannot be cancelled without HR/Admin authorization."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        leave = self._perform_review(leave, "CANCELLED")
        notify_leave_decision(leave)
        return Response(LeaveRequestSerializer(leave).data, status=status.HTTP_200_OK)

    @action(detail=False, methods=["get"], url_path="export")
    def export(self, request):
        """Export leave requests dataset as CSV or Excel."""
        from employees.services.export_service import export_dataset_response

        fmt = request.query_params.get("format", "csv")
        leaves = self.get_queryset().select_related("employee", "employee__department")
        headers = [
            "Leave ID",
            "Employee ID",
            "Employee Name",
            "Department",
            "Leave Type",
            "Start Date",
            "End Date",
            "Working Days",
            "Status",
            "Reason",
        ]
        rows = [
            [
                leave.id,
                leave.employee.employee_id,
                leave.employee.full_name,
                leave.employee.department.name
                if leave.employee.department
                else "Unassigned",
                leave.get_leave_type_display(),
                leave.start_date.strftime("%Y-%m-%d"),
                leave.end_date.strftime("%Y-%m-%d"),
                getattr(leave, "leave_days", getattr(leave, "days_count", 0)),
                leave.get_status_display(),
                leave.reason or "",
            ]
            for leave in leaves
        ]
        return export_dataset_response(
            headers=headers,
            rows=rows,
            filename_prefix="leave_requests",
            export_format=fmt,
            sheet_title="Leaves",
        )


class AttendanceViewSet(viewsets.ModelViewSet):
    """
    CRUD ViewSet for daily attendance records with check-in/out actions.
    Employees are scoped to their own records; manager+ see everyone's.
    """

    serializer_class = AttendanceRecordSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["date", "status", "check_in"]
    ordering = ["-date"]

    def get_permissions(self):
        if self.action in ["create", "update", "partial_update"]:
            return [permissions.IsAuthenticated(), IsManagerOrAbove()]
        if self.action == "destroy":
            return [permissions.IsAuthenticated(), IsHROrAdmin()]
        return [permissions.IsAuthenticated()]

    def _resolve_punch_employee(self, request):
        """Resolve target employee from request data or authenticated user profile."""
        employee_id = request.data.get("employee")
        if employee_id and is_manager_or_above(request.user):
            try:
                return Employee.objects.get(id=employee_id), None
            except Employee.DoesNotExist:
                return None, Response(
                    {"detail": "Employee not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )
        profile = getattr(request.user, "profile", None)
        employee = profile.employee if profile else None
        if not employee:
            return None, Response(
                {"detail": "No employee record associated with this account."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return employee, None

    def _apply_punch_geofence_and_shift(
        self, request, record, employee, current_time, today
    ):
        from employees.models import Shift, ShiftAssignment
        from employees.services.geofence import (
            get_client_ip,
            verify_punch_geofence,
        )

        # 1. Resolve employee shift for today if not already set
        if not record.shift:
            assignment = (
                ShiftAssignment.objects.filter(
                    employee=employee,
                    is_active=True,
                    start_date__lte=today,
                )
                .filter(Q(end_date__isnull=True) | Q(end_date__gte=today))
                .order_by("-start_date")
                .first()
            )
            if assignment:
                record.shift = assignment.shift
            else:
                dept = employee.department
                default_shift = (
                    Shift.objects.filter(department=dept, is_default=True).first()
                    if dept
                    else None
                ) or Shift.objects.filter(
                    department__isnull=True, is_default=True
                ).first()
                if default_shift:
                    record.shift = default_shift

        # 2. Geofence & IP verification
        lat = request.data.get("latitude")
        lon = request.data.get("longitude")
        client_ip = get_client_ip(request)

        is_verified, is_flagged, reason = verify_punch_geofence(lat, lon, client_ip)
        record.punch_in_latitude = lat
        record.punch_in_longitude = lon
        record.punch_in_ip = client_ip
        record.is_geofence_verified = is_verified
        record.is_flagged = is_flagged
        record.flag_reason = reason if is_flagged else ""

        # 3. Dynamic shift-based late calculation
        late_cutoff = (
            record.shift.get_late_cutoff()
            if record.shift
            else AttendanceRecord.LATE_CUTOFF
        )
        if current_time > late_cutoff:
            record.status = "LATE"
        else:
            record.status = "PRESENT"

    @action(detail=False, methods=["post"], url_path="punch")
    def punch(self, request):
        """
        Record a check-in or check-out for today.
        Creates an AttendanceRecord for today if none exists yet.
        """
        from datetime import datetime
        from decimal import Decimal

        today = timezone.now().date()
        current_time = timezone.now().time()

        employee, error_response = self._resolve_punch_employee(request)
        if error_response:
            return error_response

        record, created = AttendanceRecord.objects.get_or_create(
            employee=employee,
            date=today,
            defaults={"status": "PRESENT"},
        )

        requested_action = request.data.get("action")
        if requested_action == "check_out" or (
            not requested_action and record.check_in and not record.check_out
        ):
            if not record.check_in:
                return Response(
                    {"detail": "Cannot check out before checking in."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if record.check_out:
                return Response(
                    {"detail": "Check-out already recorded for today."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            record.check_out = current_time
            record.save()

            # Overtime tracking past scheduled shift
            if record.shift and record.shift.end_time:
                shift_end_dt = datetime.combine(today, record.shift.end_time)
                check_out_dt = datetime.combine(today, current_time)
                if check_out_dt > shift_end_dt:
                    diff_hours = (check_out_dt - shift_end_dt).total_seconds() / 3600.0
                    if diff_hours >= 0.5:
                        OvertimeRecord.objects.get_or_create(
                            employee=employee,
                            attendance_record=record,
                            date=today,
                            defaults={
                                "hours": Decimal(str(round(diff_hours, 2))),
                                "reason": f"Shift overtime past {record.shift.name} ({record.shift.end_time.strftime('%H:%M')})",
                                "status": "PENDING",
                                "compensation_type": "PAYOUT",
                            },
                        )

            return Response(
                AttendanceRecordSerializer(record).data, status=status.HTTP_200_OK
            )
        else:
            if record.check_in:
                return Response(
                    {"detail": "Check-in already recorded for today."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            self._apply_punch_geofence_and_shift(
                request, record, employee, current_time, today
            )
            record.check_in = current_time
            record.save()
            return Response(
                AttendanceRecordSerializer(record).data,
                status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
            )

    @action(detail=False, methods=["post"], url_path="punch_in")
    def punch_in(self, request):
        """
        Record check-in for today with geofence and dynamic shift late cutoff.
        """
        today = timezone.now().date()
        current_time = timezone.now().time()

        employee, error_response = self._resolve_punch_employee(request)
        if error_response:
            return error_response

        record, created = AttendanceRecord.objects.get_or_create(
            employee=employee,
            date=today,
            defaults={"status": "PRESENT"},
        )

        if record.check_in:
            return Response(
                {"detail": "Check-in already recorded for today."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        self._apply_punch_geofence_and_shift(
            request, record, employee, current_time, today
        )
        record.check_in = current_time
        record.save()
        return Response(
            AttendanceRecordSerializer(record).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    @action(detail=False, methods=["post"], url_path="punch_out")
    def punch_out(self, request):
        """
        Record check-out for today.
        Requires an AttendanceRecord with check_in already recorded.
        """
        from datetime import datetime
        from decimal import Decimal

        today = timezone.now().date()
        current_time = timezone.now().time()

        employee, error_response = self._resolve_punch_employee(request)
        if error_response:
            return error_response

        record = AttendanceRecord.objects.filter(employee=employee, date=today).first()
        if not record or not record.check_in:
            return Response(
                {"detail": "Cannot check out before checking in."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if record.check_out:
            return Response(
                {"detail": "Check-out already recorded for today."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        record.check_out = current_time
        record.save()

        # Overtime tracking past scheduled shift
        if record.shift and record.shift.end_time:
            shift_end_dt = datetime.combine(today, record.shift.end_time)
            check_out_dt = datetime.combine(today, current_time)
            if check_out_dt > shift_end_dt:
                diff_hours = (check_out_dt - shift_end_dt).total_seconds() / 3600.0
                if diff_hours >= 0.5:
                    OvertimeRecord.objects.get_or_create(
                        employee=employee,
                        attendance_record=record,
                        date=today,
                        defaults={
                            "hours": Decimal(str(round(diff_hours, 2))),
                            "reason": f"Shift overtime past {record.shift.name} ({record.shift.end_time.strftime('%H:%M')})",
                            "status": "PENDING",
                            "compensation_type": "PAYOUT",
                        },
                    )

        return Response(
            AttendanceRecordSerializer(record).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["post"], url_path="check_in")
    def check_in_today(self, request):
        """Dedicated collection action for check-in on today's record."""
        return self.punch_in(request)

    @action(detail=False, methods=["post"], url_path="check_out")
    def check_out_today(self, request):
        """Dedicated collection action for check-out on today's record."""
        return self.punch_out(request)

    @action(detail=True, methods=["post"], url_path="resolve_flag")
    def resolve_flag(self, request, pk=None):
        """HR/Manager resolves a geofence-flagged punch-in."""
        record = self.get_object()
        record.is_flagged = False
        notes = request.data.get("notes", "Flag reviewed and approved by manager.")
        record.flag_reason = f"Resolved: {notes}"
        record.save()
        return Response(
            AttendanceRecordSerializer(record).data, status=status.HTTP_200_OK
        )

    @action(detail=False, methods=["get"], url_path="my_shift")
    def my_shift(self, request):
        """Fetch the authenticated employee's active shift for today."""
        profile = getattr(request.user, "profile", None)
        emp = profile.employee if profile else None
        if not emp:
            return Response({"shift": None, "detail": "No linked employee profile."})

        today = timezone.now().date()
        assignment = (
            ShiftAssignment.objects.filter(
                employee=emp,
                is_active=True,
                start_date__lte=today,
            )
            .filter(Q(end_date__isnull=True) | Q(end_date__gte=today))
            .order_by("-start_date")
            .first()
        )
        shift = (
            assignment.shift
            if assignment
            else (
                Shift.objects.filter(department=emp.department, is_default=True).first()
                or Shift.objects.filter(
                    department__isnull=True, is_default=True
                ).first()
            )
        )
        return Response(
            {
                "employee_id": emp.employee_id,
                "employee_name": emp.full_name,
                "shift": ShiftSerializer(shift).data if shift else None,
                "assignment": ShiftAssignmentSerializer(assignment).data
                if assignment
                else None,
            }
        )

    def get_queryset(self):
        queryset = AttendanceRecord.objects.select_related("employee").all()

        employee = self.request.query_params.get("employee")
        if employee:
            queryset = queryset.filter(employee_id=employee)

        # Employees see only their own attendance
        if get_role(self.request.user) == ROLE_EMPLOYEE:
            profile = getattr(self.request.user, "profile", None)
            own_employee = profile.employee if profile else None
            queryset = (
                queryset.filter(employee=own_employee)
                if own_employee
                else queryset.none()
            )

        date_param = self.request.query_params.get("date")
        if date_param:
            queryset = queryset.filter(date=date_param)

        date_after = self.request.query_params.get("date_after")
        if date_after:
            queryset = queryset.filter(date__gte=date_after)

        date_before = self.request.query_params.get("date_before")
        if date_before:
            queryset = queryset.filter(date__lte=date_before)

        status_param = self.request.query_params.get("status")
        if status_param:
            queryset = queryset.filter(status=status_param.upper())

        return queryset

    @action(detail=True, methods=["post"])
    def check_in(self, request, pk=None):
        """Record a check-in time for an attendance record."""
        record = self.get_object()
        if record.check_in:
            return Response(
                {"detail": "Check-in already recorded for this date."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        current_time = timezone.now().time()
        if current_time > AttendanceRecord.LATE_CUTOFF:
            record.status = "LATE"
        else:
            record.status = "PRESENT"
        record.check_in = current_time
        record.save()
        return Response(
            AttendanceRecordSerializer(record).data, status=status.HTTP_200_OK
        )

    @action(detail=True, methods=["post"])
    def check_out(self, request, pk=None):
        """Record a check-out time for an attendance record."""
        record = self.get_object()
        if not record.check_in:
            return Response(
                {"detail": "Cannot check out before checking in."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if record.check_out:
            return Response(
                {"detail": "Check-out already recorded for this date."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        record.check_out = timezone.now().time()
        record.save()
        return Response(
            AttendanceRecordSerializer(record).data, status=status.HTTP_200_OK
        )

    @action(detail=False, methods=["get"], url_path="summary")
    def summary(self, request):
        """Per-employee attendance counts for a given month (default: current)."""
        today = timezone.now().date()
        try:
            year = int(request.query_params.get("year", today.year))
            month = int(request.query_params.get("month", today.month))
        except (TypeError, ValueError):
            return Response(
                {"detail": "year and month must be integers."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        records = (
            AttendanceRecord.objects.filter(date__year=year, date__month=month)
            .values("employee_id")
            .annotate(
                present=Count("id", filter=Q(status="PRESENT")),
                late=Count("id", filter=Q(status="LATE")),
                absent=Count("id", filter=Q(status="ABSENT")),
                on_leave=Count("id", filter=Q(status="LEAVE")),
                remote=Count("id", filter=Q(status="REMOTE")),
                total_days=Count("id"),
            )
        )

        employee_ids = [r["employee_id"] for r in records]
        employees = {e.id: e for e in Employee.objects.filter(id__in=employee_ids)}

        summary = []
        for row in records:
            emp = employees.get(row["employee_id"])
            if not emp:
                continue
            summary.append(
                {
                    "employee": emp.id,
                    "employee_name": emp.full_name,
                    "employee_id_code": emp.employee_id,
                    "present": row["present"],
                    "late": row["late"],
                    "absent": row["absent"],
                    "on_leave": row["on_leave"],
                    "remote": row["remote"],
                    "total_days": row["total_days"],
                }
            )

        summary.sort(key=lambda r: r["employee_name"])
        return Response({"year": year, "month": month, "summary": summary})

    @action(detail=False, methods=["get"], url_path="export")
    def export(self, request):
        """Export attendance records dataset as CSV or Excel."""
        from employees.services.export_service import export_dataset_response

        fmt = request.query_params.get("format", "csv")
        records = self.get_queryset().select_related("employee", "employee__department")
        headers = [
            "Record ID",
            "Date",
            "Employee ID",
            "Employee Name",
            "Department",
            "Status",
            "Check In",
            "Check Out",
            "Notes",
        ]
        rows = [
            [
                r.id,
                r.date.strftime("%Y-%m-%d"),
                r.employee.employee_id,
                r.employee.full_name,
                r.employee.department.name if r.employee.department else "Unassigned",
                r.get_status_display(),
                r.check_in.strftime("%H:%M:%S") if r.check_in else "",
                r.check_out.strftime("%H:%M:%S") if r.check_out else "",
                r.notes or "",
            ]
            for r in records
        ]
        return export_dataset_response(
            headers=headers,
            rows=rows,
            filename_prefix="attendance_records",
            export_format=fmt,
            sheet_title="Attendance",
        )


class PayslipViewSet(viewsets.ModelViewSet):
    """
    CRUD ViewSet for monthly payslips with bulk payroll generation.
    Employees are scoped to their own payslips; manager+ see everyone's.
    """

    serializer_class = PayslipSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["period_year", "period_month", "net_pay", "generated_at"]
    ordering = ["-period_year", "-period_month"]

    def get_permissions(self):
        if self.action in [
            "create",
            "update",
            "partial_update",
            "destroy",
            "generate",
            "summary",
            "send_email",
            "batch_email",
        ]:
            return [permissions.IsAuthenticated(), IsHROrAdmin()]
        return [permissions.IsAuthenticated()]

    def get_queryset(self):
        queryset = Payslip.objects.select_related(
            "employee", "employee__department"
        ).all()

        employee = self.request.query_params.get("employee")
        if employee:
            queryset = queryset.filter(employee_id=employee)

        # Employees see only their own payslips
        if get_role(self.request.user) == ROLE_EMPLOYEE:
            profile = getattr(self.request.user, "profile", None)
            own_employee = profile.employee if profile else None
            queryset = (
                queryset.filter(employee=own_employee)
                if own_employee
                else queryset.none()
            )

        department = self.request.query_params.get("department")
        if department:
            queryset = queryset.filter(employee__department_id=department)

        year = self.request.query_params.get("year")
        if year:
            queryset = queryset.filter(period_year=year)

        month = self.request.query_params.get("month")
        if month:
            queryset = queryset.filter(period_month=month)

        return queryset

    @action(detail=False, methods=["post"], url_path="generate")
    def generate(self, request):
        """Generate (or refresh) payslips for all active employees for a month.

        Basic salary comes from each employee's monthly salary. Existing payslips
        for the period are recalculated, so allowanes/bonuses/deductions entered
        manually are overwritten — pass them per-payslip afterwards if needed.
        """
        from django.utils import timezone

        today = timezone.now().date()
        try:
            year = int(request.data.get("year", today.year))
            month = int(request.data.get("month", today.month))
        except (TypeError, ValueError):
            return Response(
                {"detail": "year and month must be integers."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not 1 <= month <= 12:
            return Response(
                {"detail": "month must be between 1 and 12."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        created_count = 0
        updated_count = 0
        for emp in Employee.objects.filter(is_active=True):
            basic = emp.salary_monthly or (emp.salary or 0) / 12

            # Calculate approved overtime pay for payout compensation type
            from decimal import Decimal

            overtime_qs = OvertimeRecord.objects.filter(
                employee=emp,
                date__year=year,
                date__month=month,
                status="APPROVED",
                compensation_type="PAYOUT",
            )
            hourly_rate = (Decimal(str(basic)) / Decimal("160.00")).quantize(
                Decimal("0.01")
            )
            overtime_total = sum(
                (rec.hours * rec.rate_multiplier * hourly_rate) for rec in overtime_qs
            )
            overtime_total = (
                Decimal(str(overtime_total)).quantize(Decimal("0.01"))
                if overtime_qs.exists()
                else Decimal("0.00")
            )

            payslip, created = Payslip.objects.update_or_create(
                employee=emp,
                period_year=year,
                period_month=month,
                defaults={
                    "basic_salary": basic,
                    "overtime_pay": overtime_total,
                    "currency": emp.currency or "USD",
                },
            )
            overtime_qs.update(is_processed=True)
            notify_payslip_generated(payslip)
            created_count += 1 if created else 0
            updated_count += 0 if created else 1

        return Response(
            {
                "detail": f"Payroll generated for {year}-{month:02d}.",
                "created": created_count,
                "updated": updated_count,
                "total": created_count + updated_count,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["get"], url_path="export")
    def export(self, request):
        """Export payslips (filtered by year/month/department) as CSV or Excel."""
        from employees.services.export_service import export_dataset_response

        fmt = request.query_params.get("format", "csv")
        payslips = self.get_queryset().order_by(
            "period_year", "period_month", "employee__employee_id"
        )
        headers = [
            "Employee ID",
            "Employee Name",
            "Department",
            "Period",
            "Basic Salary",
            "Allowances",
            "Bonus",
            "Gross Pay",
            "Tax",
            "Other Deductions",
            "Total Deductions",
            "Net Pay",
            "Currency",
            "Generated At",
        ]
        rows = [
            [
                slip.employee.employee_id,
                slip.employee.full_name,
                slip.employee.department.name
                if slip.employee.department
                else "Unassigned",
                slip.period_label,
                float(slip.basic_salary),
                float(slip.allowances),
                float(slip.bonus),
                float(slip.gross_pay),
                float(slip.tax_deduction),
                float(slip.other_deductions),
                float(slip.total_deductions),
                float(slip.net_pay),
                slip.currency,
                slip.generated_at.strftime("%Y-%m-%d %H:%M"),
            ]
            for slip in payslips
        ]
        return export_dataset_response(
            headers=headers,
            rows=rows,
            filename_prefix="payroll_records",
            export_format=fmt,
            sheet_title="Payroll",
        )

    @action(detail=True, methods=["get"], url_path="pdf")
    def pdf(self, request, pk=None):
        """Generate and stream a branded PDF version of the payslip."""
        from employees.services.payslip_pdf import generate_payslip_pdf

        payslip = self.get_object()
        pdf_bytes = generate_payslip_pdf(payslip)
        filename = f"payslip_{payslip.employee.employee_id}_{payslip.period_year}_{payslip.period_month:02d}.pdf"

        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        return response

    @action(detail=True, methods=["post"], url_path="send_email")
    def send_email(self, request, pk=None):
        """Generate PDF and email payslip directly to the employee's registered email."""
        from django.conf import settings
        from django.core.mail import EmailMessage

        from employees.services.payslip_pdf import generate_payslip_pdf

        payslip = self.get_object()
        employee = payslip.employee

        if not employee.email:
            return Response(
                {
                    "detail": f"Employee {employee.full_name} does not have an email address configured."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        pdf_bytes = generate_payslip_pdf(payslip)
        filename = f"payslip_{employee.employee_id}_{payslip.period_year}_{payslip.period_month:02d}.pdf"
        period_str = f"{payslip.period_year}-{payslip.period_month:02d}"

        subject = f"Official Payslip for Period {period_str} — {employee.full_name}"
        body = (
            f"Dear {employee.first_name},\n\n"
            f"Please find attached your official payslip for {period_str}.\n\n"
            f"Gross Pay: {payslip.currency} {payslip.gross_pay:,.2f}\n"
            f"Net Take-Home Pay: {payslip.currency} {payslip.net_pay:,.2f}\n\n"
            "If you have any questions or discrepancies, please contact the HR & Payroll department.\n\n"
            "Best regards,\n"
            "Human Resources & Payroll Department"
        )
        from_email = getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@company.com")
        email = EmailMessage(
            subject=subject,
            body=body,
            from_email=from_email,
            to=[employee.email],
        )
        email.attach(filename, pdf_bytes, "application/pdf")
        email.send(fail_silently=False)

        return Response(
            {"detail": f"Payslip successfully emailed to {employee.email}."},
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["post"], url_path="batch_email")
    def batch_email(self, request):
        """Batch-email generated payslips for a given year and month to all active employees."""
        from django.conf import settings
        from django.core.mail import EmailMessage

        from employees.services.payslip_pdf import generate_payslip_pdf

        try:
            year = int(request.data.get("year"))
            month = int(request.data.get("month"))
        except (TypeError, ValueError):
            return Response(
                {"detail": "year and month must be provided as integers."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        payslips = self.get_queryset().filter(period_year=year, period_month=month)
        if not payslips.exists():
            return Response(
                {"detail": f"No payslips found for {year}-{month:02d}."},
                status=status.HTTP_404_NOT_FOUND,
            )

        sent_count = 0
        failed_count = 0
        from_email = getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@company.com")

        for slip in payslips:
            if not slip.employee.email:
                failed_count += 1
                continue
            try:
                pdf_bytes = generate_payslip_pdf(slip)
                filename = f"payslip_{slip.employee.employee_id}_{year}_{month:02d}.pdf"
                period_str = f"{year}-{month:02d}"
                subject = f"Official Payslip for Period {period_str} — {slip.employee.full_name}"
                body = (
                    f"Dear {slip.employee.first_name},\n\n"
                    f"Please find attached your official payslip for {period_str}.\n\n"
                    f"Gross Pay: {slip.currency} {slip.gross_pay:,.2f}\n"
                    f"Net Take-Home Pay: {slip.currency} {slip.net_pay:,.2f}\n\n"
                    "Best regards,\n"
                    "Human Resources & Payroll Department"
                )
                email = EmailMessage(
                    subject=subject,
                    body=body,
                    from_email=from_email,
                    to=[slip.employee.email],
                )
                email.attach(filename, pdf_bytes, "application/pdf")
                email.send(fail_silently=True)
                sent_count += 1
            except Exception:
                failed_count += 1

        return Response(
            {
                "detail": f"Batch email processing completed for {year}-{month:02d}.",
                "sent": sent_count,
                "skipped_or_failed": failed_count,
                "total": payslips.count(),
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["get"])
    def summary(self, request):
        """Aggregate payroll totals for a given period (default: latest year)."""
        from django.utils import timezone as dj_timezone

        today = dj_timezone.now().date()
        try:
            year = int(request.query_params.get("year", today.year))
        except (TypeError, ValueError):
            return Response(
                {"detail": "year must be an integer."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        month_param = request.query_params.get("month")
        filters = {"period_year": year}
        if month_param:
            try:
                filters["period_month"] = int(month_param)
            except (TypeError, ValueError):
                return Response(
                    {"detail": "month must be an integer."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        money_field = DecimalField(max_digits=12, decimal_places=2)
        agg = Payslip.objects.filter(**filters).aggregate(
            total_net=Coalesce(Sum("net_pay"), Value(0), output_field=money_field),
            total_gross=Coalesce(
                Sum("basic_salary") + Sum("allowances") + Sum("bonus"),
                Value(0),
                output_field=money_field,
            ),
            total_tax=Coalesce(
                Sum("tax_deduction"), Value(0), output_field=money_field
            ),
            payslip_count=Count("id"),
        )

        return Response({"year": year, **agg})


class PerformanceReviewViewSet(viewsets.ModelViewSet):
    """
    CRUD ViewSet for performance reviews with completion/acknowledgement
    workflow and aggregate rating analytics.
    """

    serializer_class = PerformanceReviewSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = [
        "employee__first_name",
        "employee__last_name",
        "employee__employee_id",
        "review_period",
        "strengths",
        "areas_for_improvement",
        "goals",
    ]
    ordering_fields = ["review_date", "review_period", "status", "created_at"]
    ordering = ["-review_date"]

    def get_permissions(self):
        if self.action in ["create", "update", "partial_update", "complete"]:
            return [permissions.IsAuthenticated(), IsManagerOrAbove()]
        if self.action == "destroy":
            return [permissions.IsAuthenticated(), IsHROrAdmin()]
        return [permissions.IsAuthenticated()]

    def get_queryset(self):
        queryset = PerformanceReview.objects.select_related(
            "employee", "employee__department", "reviewer"
        ).all()

        employee = self.request.query_params.get("employee")
        if employee:
            queryset = queryset.filter(employee_id=employee)

        department = self.request.query_params.get("department")
        if department:
            queryset = queryset.filter(employee__department_id=department)

        status_param = self.request.query_params.get("status")
        if status_param:
            queryset = queryset.filter(status=status_param.upper())

        period = self.request.query_params.get("review_period")
        if period:
            queryset = queryset.filter(review_period__icontains=period)

        # Employees see only their own reviews
        if get_role(self.request.user) == ROLE_EMPLOYEE:
            profile = getattr(self.request.user, "profile", None)
            own_employee = profile.employee if profile else None
            queryset = (
                queryset.filter(employee=own_employee)
                if own_employee
                else queryset.none()
            )

        return queryset

    @action(detail=True, methods=["post"])
    def complete(self, request, pk=None):
        """Mark a draft review as completed; records the reviewer."""
        if not is_manager_or_above(request.user):
            return Response(
                {
                    "detail": "Only managers or HR/administrators can complete a performance review."
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        review = self.get_object()
        profile = getattr(request.user, "profile", None)
        user_employee = profile.employee if profile else None
        if (review.employee.user and review.employee.user == request.user) or (
            user_employee and user_employee.id == review.employee_id
        ):
            return Response(
                {"detail": "You cannot complete your own performance review."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if review.status != "DRAFT":
            return Response(
                {
                    "detail": f"Only draft reviews can be completed (current: {review.status})."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        review.status = "COMPLETED"
        review.reviewer = request.user
        review.save(update_fields=["status", "reviewer", "updated_at"])
        notify_review_completed(review)
        return Response(
            PerformanceReviewSerializer(review).data, status=status.HTTP_200_OK
        )

    @action(detail=True, methods=["post"])
    def acknowledge(self, request, pk=None):
        """Employee acknowledgement of a completed review."""
        review = self.get_object()
        profile = getattr(request.user, "profile", None)
        user_employee = profile.employee if profile else None
        is_evaluated_employee = (
            review.employee.user and review.employee.user == request.user
        ) or (user_employee and review.employee_id == user_employee.id)
        if not is_evaluated_employee:
            return Response(
                {"detail": "You can only acknowledge your own performance review."},
                status=status.HTTP_403_FORBIDDEN,
            )
        if review.status != "COMPLETED":
            return Response(
                {
                    "detail": f"Only completed reviews can be acknowledged (current: {review.status})."
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        review.status = "ACKNOWLEDGED"
        review.save(update_fields=["status", "updated_at"])
        return Response(
            PerformanceReviewSerializer(review).data, status=status.HTTP_200_OK
        )

    @action(detail=False, methods=["get"])
    def summary(self, request):
        """Aggregate review analytics: averages, distribution, top performers."""
        if not is_manager_or_above(request.user):
            return Response(
                {
                    "detail": "Only managers or HR/administrators can view performance analytics."
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        reviews = list(
            PerformanceReview.objects.select_related(
                "employee", "employee__department"
            ).filter(status__in=["COMPLETED", "ACKNOWLEDGED"])
        )

        total = len(reviews)
        if total == 0:
            return Response(
                {
                    "total_reviews": 0,
                    "average_overall_rating": 0,
                    "distribution": {},
                    "top_performers": [],
                    "department_averages": [],
                }
            )

        label_order = [
            "Outstanding",
            "Exceeds Expectations",
            "Meets Expectations",
            "Needs Improvement",
            "Unsatisfactory",
        ]
        distribution = {label: 0 for label in label_order}
        rating_sum = 0.0

        by_employee = {}
        by_department = {}

        for review in reviews:
            rating = review.overall_rating
            rating_sum += rating
            distribution[review.rating_label] = (
                distribution.get(review.rating_label, 0) + 1
            )

            emp = review.employee
            by_employee.setdefault(
                emp.id,
                {
                    "employee": emp.id,
                    "employee_name": emp.full_name,
                    "employee_id_code": emp.employee_id,
                    "position": emp.position,
                    "department": emp.department.name if emp.department else None,
                    "ratings": [],
                },
            )["ratings"].append(rating)

            dept_name = emp.department.name if emp.department else "Unassigned"
            by_department.setdefault(dept_name, []).append(rating)

        top_performers = sorted(
            (
                {
                    **data,
                    "average_rating": round(
                        sum(data["ratings"]) / len(data["ratings"]), 2
                    ),
                    "review_count": len(data["ratings"]),
                }
                for data in by_employee.values()
            ),
            key=lambda d: d["average_rating"],
            reverse=True,
        )[:5]
        for performer in top_performers:
            performer.pop("ratings", None)

        department_averages = sorted(
            (
                {
                    "department": dept,
                    "average_rating": round(sum(ratings) / len(ratings), 2),
                    "review_count": len(ratings),
                }
                for dept, ratings in by_department.items()
            ),
            key=lambda d: d["average_rating"],
            reverse=True,
        )

        return Response(
            {
                "total_reviews": total,
                "average_overall_rating": round(rating_sum / total, 2),
                "distribution": distribution,
                "top_performers": top_performers,
                "department_averages": department_averages,
            }
        )


class CalendarFeedAPIView(APIView):
    """
    Publicly accessible endpoint (authenticated by secure token)
    for iCalendar (.ics) calendar synchronization (RFC 5545).
    """

    permission_classes = [permissions.AllowAny]

    def get(self, request, token):
        from employees.models import (
            Holiday,
            LeaveRequest,
            PerformanceReview,
            UserProfile,
        )
        from employees.services.calendar_feed import generate_icalendar_feed

        if not token:
            raise Http404("Calendar feed token missing.")

        try:
            profile = UserProfile.objects.select_related("user", "employee").get(
                calendar_token=token
            )
        except UserProfile.DoesNotExist:
            raise Http404("Invalid calendar feed token.") from None

        # Determine events based on role
        holidays = Holiday.objects.all().order_by("date")

        if profile.role in ["ADMIN", "HR"]:
            leaves = LeaveRequest.objects.filter(status="APPROVED").select_related(
                "employee"
            )
            reviews = PerformanceReview.objects.select_related("employee").all()
        elif profile.role == "MANAGER":
            emp = profile.employee
            if emp:
                leaves = LeaveRequest.objects.filter(
                    Q(employee=emp) | Q(employee__manager=emp), status="APPROVED"
                ).select_related("employee")
            else:
                leaves = LeaveRequest.objects.none()
            reviews = PerformanceReview.objects.filter(
                reviewer=profile.user
            ).select_related("employee")
        else:
            emp = profile.employee
            leaves = (
                LeaveRequest.objects.filter(
                    employee=emp, status="APPROVED"
                ).select_related("employee")
                if emp
                else LeaveRequest.objects.none()
            )
            reviews = PerformanceReview.objects.none()

        ics_text = generate_icalendar_feed(profile, holidays, leaves, reviews)
        response = HttpResponse(ics_text, content_type="text/calendar; charset=utf-8")
        response["Content-Disposition"] = 'inline; filename="ems_calendar.ics"'
        return response


class CalendarTokenAPIView(APIView):
    """
    Retrieve or regenerate the authenticated user's private calendar subscription token & feed URL.
    """

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        profile = getattr(request.user, "profile", None)
        if not profile:
            return Response(
                {"detail": "User profile not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        token = profile.get_or_create_calendar_token()
        feed_url = request.build_absolute_uri(f"/api/calendar/feed/{token}/")
        webcal_url = feed_url.replace("http://", "webcal://").replace(
            "https://", "webcal://"
        )

        return Response(
            {
                "calendar_token": token,
                "feed_url": feed_url,
                "webcal_url": webcal_url,
            }
        )

    def post(self, request):
        """Regenerate calendar token (invalidates old subscription URLs)."""
        import secrets

        profile = getattr(request.user, "profile", None)
        if not profile:
            return Response(
                {"detail": "User profile not found."},
                status=status.HTTP_404_NOT_FOUND,
            )
        profile.calendar_token = secrets.token_urlsafe(32)
        profile.save(update_fields=["calendar_token"])
        feed_url = request.build_absolute_uri(
            f"/api/calendar/feed/{profile.calendar_token}/"
        )
        webcal_url = feed_url.replace("http://", "webcal://").replace(
            "https://", "webcal://"
        )

        return Response(
            {
                "detail": "Calendar token successfully regenerated.",
                "calendar_token": profile.calendar_token,
                "feed_url": feed_url,
                "webcal_url": webcal_url,
            }
        )


class ShiftViewSet(viewsets.ModelViewSet):
    """
    CRUD ViewSet for Work Shifts.
    Reads: all authenticated users. Writes: HR/Admin only.
    """

    queryset = Shift.objects.select_related("department").all()
    serializer_class = ShiftSerializer
    permission_classes = [IsAuthenticatedReadOnlyOrStaff]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "code", "description"]
    ordering_fields = ["start_time", "name"]


class ShiftAssignmentViewSet(viewsets.ModelViewSet):
    """
    CRUD ViewSet for assigning shifts to employees.
    Employees see their own assignments; HR/Managers see all.
    """

    queryset = ShiftAssignment.objects.select_related("employee", "shift").all()
    serializer_class = ShiftAssignmentSerializer
    permission_classes = [IsAuthenticatedReadOnlyOrStaff]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = [
        "employee__first_name",
        "employee__last_name",
        "employee__employee_id",
        "shift__name",
    ]
    ordering_fields = ["start_date", "created_at"]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        role = get_role(user)
        if role == ROLE_EMPLOYEE:
            profile = getattr(user, "profile", None)
            emp = profile.employee if profile else None
            return qs.filter(employee=emp) if emp else qs.none()
        return qs


class OfficeLocationViewSet(viewsets.ModelViewSet):
    """
    CRUD ViewSet for registered office premises geofences and IP ranges.
    """

    queryset = OfficeLocation.objects.all()
    serializer_class = OfficeLocationSerializer
    permission_classes = [IsAuthenticatedReadOnlyOrStaff]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["name", "address", "allowed_ip_ranges"]
    ordering_fields = ["name", "created_at"]


class OvertimeRecordViewSet(viewsets.ModelViewSet):
    """
    CRUD ViewSet for overtime hours logging and manager approval workflows.
    """

    queryset = OvertimeRecord.objects.select_related(
        "employee", "attendance_record", "approved_by"
    ).all()
    serializer_class = OvertimeRecordSerializer
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = [
        "employee__first_name",
        "employee__last_name",
        "employee__employee_id",
        "reason",
    ]
    ordering_fields = ["date", "hours", "created_at"]

    def get_queryset(self):
        qs = super().get_queryset()
        user = self.request.user
        role = get_role(user)
        if role == ROLE_EMPLOYEE:
            profile = getattr(user, "profile", None)
            emp = profile.employee if profile else None
            return qs.filter(employee=emp) if emp else qs.none()
        return qs

    def perform_create(self, serializer):
        user = self.request.user
        role = get_role(user)
        if role == ROLE_EMPLOYEE and "employee" not in self.request.data:
            profile = getattr(user, "profile", None)
            if profile and profile.employee:
                serializer.save(employee=profile.employee)
                return
        serializer.save()

    @action(detail=True, methods=["post"], url_path="approve")
    def approve(self, request, pk=None):
        """Manager/HR approves an overtime request."""
        from decimal import Decimal

        if not is_hr_or_above(request.user) and get_role(request.user) != ROLE_MANAGER:
            return Response(
                {"detail": "Only managers or HR/Admins can approve overtime."},
                status=status.HTTP_403_FORBIDDEN,
            )
        rec = self.get_object()
        if rec.status == "APPROVED":
            return Response(
                {"detail": "Overtime request is already approved."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        rec.status = "APPROVED"
        rec.approved_by = request.user
        rec.approved_at = timezone.now()

        # If comp-off, credit to employee comp_off_days immediately
        if rec.compensation_type == "COMP_OFF" and not rec.is_processed:
            # 8 hours of overtime = 1 compensatory leave day
            comp_days = (rec.hours / Decimal("8.00")).quantize(Decimal("0.01"))
            rec.employee.comp_off_days += comp_days
            rec.employee.save(update_fields=["comp_off_days"])
            rec.is_processed = True

        rec.save()
        return Response(OvertimeRecordSerializer(rec).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="reject")
    def reject(self, request, pk=None):
        """Manager/HR rejects an overtime request."""
        if not is_hr_or_above(request.user) and get_role(request.user) != ROLE_MANAGER:
            return Response(
                {"detail": "Only managers or HR/Admins can reject overtime."},
                status=status.HTTP_403_FORBIDDEN,
            )
        rec = self.get_object()
        rec.status = "REJECTED"
        rec.approved_by = request.user
        rec.approved_at = timezone.now()
        rec.save()
        return Response(OvertimeRecordSerializer(rec).data, status=status.HTTP_200_OK)


# ---------------------------------------------------------------------------
# Employee Lifecycle (Onboarding & Offboarding) ViewSets
# ---------------------------------------------------------------------------


def _accessible_workflows_queryset(user):
    """
    Scope LifecycleWorkflow queryset according to RBAC:
    - ADMIN / HR: all workflows
    - MANAGER: direct reports' workflows + workflows with tasks assigned to them
    - EMPLOYEE: own workflow + workflows with tasks assigned to them
    """
    qs = LifecycleWorkflow.objects.select_related(
        "employee",
        "employee__department",
        "employee__manager",
        "template",
        "initiated_by",
        "approved_by",
        "cancelled_by",
        "account_deactivated_by",
    ).prefetch_related("tasks", "tasks__attachments", "tasks__assigned_to")

    if is_hr_or_above(user):
        return qs

    profile = getattr(user, "profile", None)
    own_emp = profile.employee if profile else None
    role = get_role(user)

    if role == ROLE_MANAGER and own_emp:
        return qs.filter(
            Q(employee__manager=own_emp)
            | Q(employee=own_emp)
            | Q(tasks__assigned_to=user)
        ).distinct()

    if own_emp:
        return qs.filter(
            Q(employee=own_emp) | Q(tasks__assigned_to=user)
        ).distinct()

    return qs.filter(tasks__assigned_to=user).distinct()


def _can_modify_task(user, task):
    """True if user is HR/Admin, the task assignee, or direct manager of the employee."""
    if is_hr_or_above(user):
        return True
    if task.assigned_to_id == user.id:
        return True
    return bool(
        get_role(user) == ROLE_MANAGER
        and is_direct_manager(user, task.workflow.employee)
    )


class WorkflowTemplateViewSet(viewsets.ModelViewSet):
    """
    Reusable onboarding/offboarding workflow templates.
    Reads: any authenticated user. Writes: HR / Admin only.
    """

    serializer_class = WorkflowTemplateSerializer
    permission_classes = [IsAuthenticatedReadOnlyOrHROrAdmin]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["name", "workflow_type", "created_at"]
    ordering = ["workflow_type", "name"]

    def get_queryset(self):
        qs = WorkflowTemplate.objects.select_related(
            "department", "created_by"
        ).prefetch_related("tasks")
        wf_type = self.request.query_params.get("workflow_type")
        if wf_type:
            qs = qs.filter(workflow_type=wf_type.upper())
        dept = self.request.query_params.get("department")
        if dept:
            qs = qs.filter(department_id=dept)
        is_active = self.request.query_params.get("is_active")
        if is_active in ("true", "false"):
            qs = qs.filter(is_active=(is_active == "true"))
        search = self.request.query_params.get("search")
        if search:
            qs = qs.filter(
                Q(name__icontains=search)
                | Q(job_role__icontains=search)
                | Q(description__icontains=search)
            )
        return qs

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)


class LifecycleWorkflowViewSet(viewsets.ModelViewSet):
    """
    Manage employee onboarding and offboarding workflows.
    RBAC-scoped per role; critical transitions use transactional services.
    """

    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["created_at", "start_date", "target_completion_date", "status"]
    ordering = ["-created_at"]

    def get_serializer_class(self):
        if self.action == "retrieve":
            return LifecycleWorkflowDetailSerializer
        return LifecycleWorkflowSerializer

    def get_queryset(self):
        qs = _accessible_workflows_queryset(self.request.user)
        params = self.request.query_params

        wf_type = params.get("workflow_type")
        if wf_type:
            qs = qs.filter(workflow_type=wf_type.upper())

        wf_status = params.get("status")
        if wf_status:
            qs = qs.filter(status=wf_status.upper())

        dept = params.get("department")
        if dept:
            qs = qs.filter(employee__department_id=dept)

        employee = params.get("employee")
        if employee:
            qs = qs.filter(employee_id=employee)

        search = params.get("search")
        if search:
            qs = qs.filter(
                Q(employee__first_name__icontains=search)
                | Q(employee__last_name__icontains=search)
                | Q(employee__employee_id__icontains=search)
                | Q(employee__position__icontains=search)
                | Q(reason__icontains=search)
            )
        return qs

    def create(self, request, *args, **kwargs):
        return Response(
            {
                "detail": "Use /api/lifecycle-workflows/initiate-onboarding/ or "
                "/api/lifecycle-workflows/initiate-offboarding/."
            },
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    def update(self, request, *args, **kwargs):
        if not is_hr_or_above(request.user):
            raise PermissionDenied("Only HR or Admin can update workflows.")
        return super().update(request, *args, **kwargs)

    def partial_update(self, request, *args, **kwargs):
        if not is_hr_or_above(request.user):
            raise PermissionDenied("Only HR or Admin can update workflows.")
        return super().partial_update(request, *args, **kwargs)

    def destroy(self, request, *args, **kwargs):
        return Response(
            {"detail": "Workflows cannot be deleted; use the cancel action instead."},
            status=status.HTTP_405_METHOD_NOT_ALLOWED,
        )

    @action(detail=False, methods=["post"], url_path="initiate-onboarding")
    def initiate_onboarding_action(self, request):
        if not is_hr_or_above(request.user):
            raise PermissionDenied("Only HR or Admin can initiate onboarding.")
        serializer = InitiateOnboardingSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            workflow = initiate_onboarding(
                employee=data["employee"],
                initiated_by=request.user,
                template=data.get("template"),
                start_date=data.get("start_date"),
                target_completion_date=data.get("target_completion_date"),
                reason=data.get("reason", ""),
                notes=data.get("notes", ""),
            )
        except DjangoValidationError as exc:
            raise ValidationError({"detail": exc.messages}) from exc
        return Response(
            LifecycleWorkflowDetailSerializer(workflow).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=False, methods=["post"], url_path="initiate-offboarding")
    def initiate_offboarding_action(self, request):
        if not is_hr_or_above(request.user):
            raise PermissionDenied("Only HR or Admin can initiate offboarding.")
        serializer = InitiateOffboardingSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        try:
            workflow = initiate_offboarding(
                employee=data["employee"],
                initiated_by=request.user,
                reason=data["reason"],
                last_working_day=data["last_working_day"],
                template=data.get("template"),
                start_date=data.get("start_date"),
                target_completion_date=data.get("target_completion_date"),
                notes=data.get("notes", ""),
            )
        except DjangoValidationError as exc:
            raise ValidationError({"detail": exc.messages}) from exc
        return Response(
            LifecycleWorkflowDetailSerializer(workflow).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=["post"], url_path="complete")
    def complete(self, request, pk=None):
        if not is_hr_or_above(request.user):
            raise PermissionDenied(
                "Only HR or Admin can approve and complete workflows."
            )
        workflow = self.get_object()
        notes = request.data.get("notes", "")
        try:
            workflow = lifecycle_complete_workflow(workflow, request.user, notes=notes)
        except DjangoValidationError as exc:
            raise ValidationError({"detail": exc.messages}) from exc
        return Response(
            LifecycleWorkflowDetailSerializer(workflow).data, status=status.HTTP_200_OK
        )

    @action(detail=True, methods=["post"], url_path="cancel")
    def cancel(self, request, pk=None):
        if not is_hr_or_above(request.user):
            raise PermissionDenied("Only HR or Admin can cancel workflows.")
        workflow = self.get_object()
        reason = request.data.get("reason", "")
        try:
            workflow = lifecycle_cancel_workflow(workflow, request.user, reason=reason)
        except DjangoValidationError as exc:
            raise ValidationError({"detail": exc.messages}) from exc
        return Response(
            LifecycleWorkflowDetailSerializer(workflow).data, status=status.HTTP_200_OK
        )

    @action(detail=True, methods=["post"], url_path="deactivate-account")
    def deactivate_account(self, request, pk=None):
        if not is_admin(request.user):
            raise PermissionDenied(
                "Only Administrators can deactivate employee accounts."
            )
        workflow = self.get_object()
        force = bool(request.data.get("force", False))
        try:
            workflow = lifecycle_deactivate_account(
                workflow, request.user, force=force
            )
        except DjangoValidationError as exc:
            raise ValidationError({"detail": exc.messages}) from exc
        return Response(
            LifecycleWorkflowDetailSerializer(workflow).data, status=status.HTTP_200_OK
        )

    @action(detail=True, methods=["get"], url_path="offboarding-summary")
    def offboarding_summary(self, request, pk=None):
        if not is_hr_or_above(request.user):
            raise PermissionDenied(
                "Only HR or Admin can access offboarding payroll and leave summaries."
            )
        workflow = self.get_object()
        return Response(
            get_offboarding_hr_summary(workflow.employee), status=status.HTTP_200_OK
        )

    @action(detail=True, methods=["get"], url_path="audit-logs")
    def audit_logs(self, request, pk=None):
        workflow = self.get_object()
        logs = workflow.audit_logs.select_related(
            "actor", "task", "previous_assignee", "new_assignee"
        ).all()
        return Response(
            WorkflowAuditLogSerializer(logs, many=True).data, status=status.HTTP_200_OK
        )

    @action(detail=False, methods=["get"], url_path="stats")
    def stats(self, request):
        qs = _accessible_workflows_queryset(request.user)
        active_onboarding = qs.filter(
            workflow_type="ONBOARDING",
            status__in=LifecycleWorkflow.ACTIVE_STATUSES,
        ).count()
        active_offboarding = qs.filter(
            workflow_type="OFFBOARDING",
            status__in=LifecycleWorkflow.ACTIVE_STATUSES,
        ).count()
        completed_workflows = qs.filter(status="COMPLETED").count()
        cancelled_workflows = qs.filter(status="CANCELLED").count()
        pending_approvals = qs.filter(status="PENDING_APPROVAL").count()

        today = timezone.localdate()
        overdue_tasks = (
            WorkflowTask.objects.filter(
                workflow__in=qs,
                workflow__status__in=LifecycleWorkflow.ACTIVE_STATUSES,
                due_date__isnull=False,
                due_date__lt=today,
            )
            .exclude(status="COMPLETED")
            .count()
        )

        workflows_list = list(qs.prefetch_related("tasks"))
        avg_completion = (
            round(
                sum(w.completion_percentage for w in workflows_list)
                / len(workflows_list)
            )
            if workflows_list
            else 0
        )

        return Response(
            {
                "total_workflows": len(workflows_list),
                "active_onboarding": active_onboarding,
                "active_offboarding": active_offboarding,
                "completed_workflows": completed_workflows,
                "cancelled_workflows": cancelled_workflows,
                "pending_approvals": pending_approvals,
                "overdue_tasks": overdue_tasks,
                "average_completion_percentage": avg_completion,
            },
            status=status.HTTP_200_OK,
        )

    @action(detail=False, methods=["post"], url_path="check-deadlines")
    def check_deadlines(self, request):
        if not is_hr_or_above(request.user):
            raise PermissionDenied("Only HR or Admin can trigger deadline checks.")
        result = check_task_deadlines()
        return Response(result, status=status.HTTP_200_OK)


class WorkflowTaskViewSet(viewsets.ModelViewSet):
    """
    Manage tasks inside lifecycle workflows with strict RBAC enforcement.
    """

    serializer_class = WorkflowTaskSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [filters.OrderingFilter]
    ordering_fields = ["order", "due_date", "priority", "status", "created_at"]
    ordering = ["order", "due_date", "id"]

    def get_queryset(self):
        accessible_workflows = _accessible_workflows_queryset(self.request.user)
        qs = (
            WorkflowTask.objects.select_related(
                "workflow",
                "workflow__employee",
                "assigned_to",
                "approved_by",
                "completed_by",
            )
            .prefetch_related("attachments", "attachments__uploaded_by")
            .filter(workflow__in=accessible_workflows)
        )
        params = self.request.query_params
        workflow_id = params.get("workflow")
        if workflow_id:
            qs = qs.filter(workflow_id=workflow_id)
        task_status = params.get("status")
        if task_status:
            qs = qs.filter(status=task_status.upper())
        priority = params.get("priority")
        if priority:
            qs = qs.filter(priority=priority.upper())
        assigned_to = params.get("assigned_to")
        if assigned_to:
            qs = qs.filter(assigned_to_id=assigned_to)
        if params.get("my_tasks", "").lower() == "true":
            profile = getattr(self.request.user, "profile", None)
            own_emp = profile.employee if profile else None
            if own_emp:
                qs = qs.filter(
                    Q(assigned_to=self.request.user) | Q(workflow__employee=own_emp)
                )
            else:
                qs = qs.filter(assigned_to=self.request.user)
        if params.get("overdue", "").lower() == "true":
            today = timezone.localdate()
            qs = qs.filter(due_date__isnull=False, due_date__lt=today).exclude(
                status="COMPLETED"
            )
        return qs

    def perform_create(self, serializer):
        if not is_hr_or_above(self.request.user):
            raise PermissionDenied("Only HR or Admin can add workflow tasks.")
        task = serializer.save()
        record_audit(
            task.workflow,
            action="TASK_CREATED",
            actor=self.request.user,
            task=task,
            new_status=task.status,
            new_assignee=task.assigned_to,
            details=f"Task '{task.title}' added.",
        )

    def perform_update(self, serializer):
        task = self.get_object()
        if not _can_modify_task(self.request.user, task):
            raise PermissionDenied("You do not have permission to update this task.")
        if not is_hr_or_above(self.request.user):
            # Non-HR users can only update status and completion_notes
            allowed_keys = {"status", "completion_notes"}
            extra = set(self.request.data.keys()) - allowed_keys
            if extra:
                raise PermissionDenied(
                    "You can only update task status and completion notes."
                )
        serializer.save()

    def perform_destroy(self, instance):
        if not is_hr_or_above(self.request.user):
            raise PermissionDenied("Only HR or Admin can delete workflow tasks.")
        record_audit(
            instance.workflow,
            action="TASK_DELETED",
            actor=self.request.user,
            previous_status=instance.status,
            details=f"Task '{instance.title}' deleted.",
        )
        instance.delete()

    @action(detail=True, methods=["post"], url_path="update-status")
    def update_status(self, request, pk=None):
        task = self.get_object()
        if not _can_modify_task(request.user, task):
            raise PermissionDenied("You do not have permission to update this task.")
        new_status = (request.data.get("status") or "").upper()
        valid = {choice[0] for choice in WorkflowTask.STATUS_CHOICES}
        if new_status not in valid:
            raise ValidationError(
                {"status": f"Invalid status. Choose from: {', '.join(sorted(valid))}."}
            )
        notes = request.data.get("completion_notes")
        try:
            task = lifecycle_update_task_status(
                task, new_status, request.user, completion_notes=notes
            )
        except DjangoValidationError as exc:
            raise ValidationError({"detail": exc.messages}) from exc
        return Response(WorkflowTaskSerializer(task).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="complete")
    def complete(self, request, pk=None):
        task = self.get_object()
        if not _can_modify_task(request.user, task):
            raise PermissionDenied("You do not have permission to complete this task.")
        notes = request.data.get("completion_notes", "")
        try:
            task = lifecycle_update_task_status(
                task, "COMPLETED", request.user, completion_notes=notes
            )
        except DjangoValidationError as exc:
            raise ValidationError({"detail": exc.messages}) from exc
        return Response(WorkflowTaskSerializer(task).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="assign")
    def assign(self, request, pk=None):
        task = self.get_object()
        user = request.user
        if not (
            is_hr_or_above(user)
            or (
                get_role(user) == ROLE_MANAGER
                and is_direct_manager(user, task.workflow.employee)
            )
        ):
            raise PermissionDenied("You do not have permission to reassign this task.")
        assignee_id = request.data.get("assigned_to")
        new_assignee = None
        if assignee_id is not None and assignee_id != "":
            from django.contrib.auth.models import User

            try:
                new_assignee = User.objects.get(pk=assignee_id, is_active=True)
            except User.DoesNotExist as exc:
                raise ValidationError(
                    {"assigned_to": "Active user not found."}
                ) from exc
        try:
            task = lifecycle_assign_task(task, new_assignee, user)
        except DjangoValidationError as exc:
            raise ValidationError({"detail": exc.messages}) from exc
        return Response(WorkflowTaskSerializer(task).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="approve")
    def approve(self, request, pk=None):
        task = self.get_object()
        user = request.user
        if not (
            is_hr_or_above(user)
            or (
                get_role(user) == ROLE_MANAGER
                and is_direct_manager(user, task.workflow.employee)
            )
        ):
            raise PermissionDenied("Only HR/Admin or direct managers can approve tasks.")
        notes = request.data.get("notes", "")
        try:
            task = lifecycle_approve_task(task, user, notes=notes)
        except DjangoValidationError as exc:
            raise ValidationError({"detail": exc.messages}) from exc
        return Response(WorkflowTaskSerializer(task).data, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="attachments")
    def upload_attachment(self, request, pk=None):
        task = self.get_object()
        profile = getattr(request.user, "profile", None)
        own_emp = profile.employee if profile else None
        is_workflow_owner = bool(own_emp and task.workflow.employee_id == own_emp.id)
        if not (_can_modify_task(request.user, task) or is_workflow_owner):
            raise PermissionDenied(
                "You do not have permission to upload attachments to this task."
            )
        payload = {
            "task": task.id,
            "file": request.FILES.get("file"),
            "description": request.data.get("description", ""),
        }
        serializer = WorkflowAttachmentSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        attachment = serializer.save(uploaded_by=request.user)
        record_audit(
            task.workflow,
            action="ATTACHMENT_UPLOADED",
            actor=request.user,
            task=task,
            details=f"Uploaded '{os.path.basename(attachment.file.name)}'.",
        )
        return Response(
            WorkflowAttachmentSerializer(attachment).data,
            status=status.HTTP_201_CREATED,
        )


class WorkflowAttachmentViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Secure access and download for workflow task attachments.
    """

    serializer_class = WorkflowAttachmentSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        accessible_workflows = _accessible_workflows_queryset(self.request.user)
        return WorkflowAttachment.objects.select_related(
            "task", "task__workflow", "uploaded_by"
        ).filter(task__workflow__in=accessible_workflows)

    @action(detail=True, methods=["get"], url_path="download")
    def download(self, request, pk=None):
        attachment = self.get_object()
        if not attachment.file:
            raise Http404("Attachment file not found.")
        filename = os.path.basename(attachment.file.name)
        response = FileResponse(
            attachment.file.open("rb"), as_attachment=False, filename=filename
        )
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Disposition"] = f'inline; filename="{filename}"'
        return response
