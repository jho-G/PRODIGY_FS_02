"""
Employee Management System — Comprehensive Test Suite
======================================================
Tests are organized by concern:

  EmployeeModelTests         — Model-level business logic
  EmployeeAPITests           — CRUD API surface
  LeaveWorkflowTests         — Leave submission & approval workflow
  PayslipTests               — Payroll generation & calculation
  AttendanceTests            — Check-in/out and summary
  PerformanceReviewTests     — Review lifecycle
  RolePermissionTests        — RBAC matrix (who can do what)
  LeaveBalanceTests          — Working-day calculation, leave deduction
  HolidayAPITests            — Holiday CRUD and duplicate guard
  EmploymentHistoryTests     — Audit trail (hire/promo/transfer/exit)
  NotificationFlowTests      — Leave/payslip notification triggers
  SecurityTests              — Authentication, injection, rate-limit edges
  SerializerValidationTests  — Serializer-level field validation
  HealthCheckTests           — /health/ endpoint availability
  IntegrationTests           — End-to-end request→model→response flows
"""

import shutil
import tempfile
from datetime import date, time, timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from employees.services.geofence import (
    haversine_distance,
    is_ip_allowed,
    verify_punch_geofence,
)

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
    UserProfile,
    WorkflowAuditLog,
    WorkflowTask,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _days_ago(days):
    return date.today() - timedelta(days=days)


def _user_with_role(username, role, employee=None):
    """Create a user with a UserProfile role and optional linked employee."""
    user = User.objects.create_user(username=username, password="pass12345")
    UserProfile.objects.create(user=user, role=role, employee=employee)
    return user


def _make_employee(employee_id, **kwargs):
    """Create a minimal Employee, merging in any overrides."""
    defaults = dict(
        first_name="Test",
        last_name="Employee",
        email=f"{employee_id.lower()}@example.com",
        date_of_birth=date(1990, 1, 1),
        gender="M",
        address="Addis Ababa",
        employee_id=employee_id,
        position="Tester",
        salary=60000,
    )
    defaults.update(kwargs)
    return Employee.objects.create(**defaults)


# ---------------------------------------------------------------------------
# Model Tests
# ---------------------------------------------------------------------------


class EmployeeModelTests(APITestCase):
    def setUp(self):
        self.department = Department.objects.create(name="Engineering")

    def test_monthly_salary_derived_from_annual(self):
        employee = Employee.objects.create(
            first_name="Selam",
            last_name="Girma",
            email="selam.girma@example.com",
            date_of_birth=date(1995, 5, 10),
            gender="F",
            address="Addis Ababa",
            employee_id="EMP-9001",
            department=self.department,
            position="Software Engineer",
            salary=60000,
        )
        self.assertEqual(str(employee.salary_monthly), "5000.00")

    def test_years_of_service_from_hire_date(self):
        employee = Employee.objects.create(
            first_name="Yonas",
            last_name="Bekele",
            email="yonas.bekele@example.com",
            date_of_birth=date(1990, 1, 1),
            gender="M",
            address="Addis Ababa",
            employee_id="EMP-9002",
            department=self.department,
            position="DevOps Engineer",
            salary=90000,
        )
        Employee.objects.filter(pk=employee.pk).update(hire_date=_days_ago(800))
        employee.refresh_from_db()
        self.assertGreaterEqual(employee.years_of_service, 2)

    def test_effective_experience_includes_prior(self):
        employee = Employee(
            first_name="Liya",
            last_name="Tesfaye",
            email="liya.tesfaye@example.com",
            date_of_birth=date(1992, 3, 3),
            gender="F",
            address="Addis Ababa",
            employee_id="EMP-9003",
            department=self.department,
            position="Data Analyst",
            salary=70000,
            total_experience_years=5,
        )
        self.assertEqual(
            employee.effective_experience_years, 5 + employee.years_of_service
        )

    def test_salary_monthly_updates_on_annual_salary_change(self):
        employee = Employee.objects.create(
            first_name="Hana",
            last_name="Tadesse",
            email="hana.tadesse@example.com",
            date_of_birth=date(1993, 4, 15),
            gender="F",
            address="Addis Ababa",
            employee_id="EMP-9004",
            department=self.department,
            position="Product Designer",
            salary=60000,
        )
        self.assertEqual(str(employee.salary_monthly), "5000.00")
        employee.salary = 72000
        employee.save()
        employee.refresh_from_db()
        self.assertEqual(str(employee.salary_monthly), "6000.00")

    def test_custom_hire_date_persisted_on_creation(self):
        past_hire_date = date(2020, 1, 15)
        employee = Employee.objects.create(
            first_name="Dawit",
            last_name="Solomon",
            email="dawit.solomon@example.com",
            date_of_birth=date(1988, 8, 20),
            gender="M",
            address="Addis Ababa",
            employee_id="EMP-9005",
            department=self.department,
            position="Tech Lead",
            salary=96000,
            hire_date=past_hire_date,
        )
        employee.refresh_from_db()
        self.assertEqual(employee.hire_date, past_hire_date)
        self.assertGreaterEqual(employee.years_of_service, 4)

    def test_full_name_property(self):
        emp = _make_employee("EMP-9006", first_name="Abel", last_name="Tesfaye")
        self.assertEqual(emp.full_name, "Abel Tesfaye")

    def test_str_representation(self):
        emp = _make_employee("EMP-9007", first_name="Sara", last_name="Haile")
        self.assertIn("EMP-9007", str(emp))
        self.assertIn("Sara", str(emp))

    def test_annual_leave_remaining_default(self):
        emp = _make_employee("EMP-9008", annual_leave_days=20)
        # No approved leaves yet
        self.assertEqual(emp.annual_leave_remaining, 20)


# ---------------------------------------------------------------------------
# Employee API Tests
# ---------------------------------------------------------------------------


class EmployeeAPITests(APITestCase):
    def setUp(self):
        self.user = _user_with_role("admin", "ADMIN")
        self.client.force_authenticate(user=self.user)
        self.department = Department.objects.create(name="Finance")
        self.employee = Employee.objects.create(
            first_name="Meron",
            last_name="Alemu",
            email="meron.alemu@example.com",
            date_of_birth=date(1993, 7, 21),
            gender="F",
            address="Addis Ababa",
            employee_id="EMP-9101",
            department=self.department,
            position="Accountant",
            salary=72000,
        )

    def test_create_employee_sets_created_by(self):
        payload = {
            "first_name": "Dawit",
            "last_name": "Negash",
            "email": "dawit.negash@example.com",
            "date_of_birth": "1994-02-14",
            "gender": "M",
            "address": "Addis Ababa",
            "employee_id": "EMP-9102",
            "position": "QA Engineer",
            "salary": "65000",
        }
        response = self.client.post("/api/employees/", payload)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        employee = Employee.objects.get(employee_id="EMP-9102")
        self.assertEqual(employee.created_by, self.user)
        self.assertEqual(str(employee.salary_monthly), "5416.67")

    def test_soft_delete_and_restore(self):
        response = self.client.delete(f"/api/employees/{self.employee.id}/")
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.employee.refresh_from_db()
        self.assertFalse(self.employee.is_active)

        response = self.client.post(f"/api/employees/{self.employee.id}/restore/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.employee.refresh_from_db()
        self.assertTrue(self.employee.is_active)

    def test_stats_include_payroll_metrics(self):
        response = self.client.get("/api/employees/stats/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["total_employees"], 1)
        self.assertGreater(float(response.data["total_monthly_payroll"]), 0)

    def test_authentication_required(self):
        self.client.force_authenticate(user=None)
        response = self.client.get("/api/employees/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_duplicate_employee_id_rejected(self):
        payload = {
            "first_name": "Another",
            "last_name": "Employee",
            "email": "another.employee@example.com",
            "date_of_birth": "1990-01-01",
            "gender": "M",
            "address": "Addis Ababa",
            "employee_id": "EMP-9101",  # already exists
            "position": "Analyst",
            "salary": "50000",
        }
        response = self.client.post("/api/employees/", payload)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_duplicate_email_rejected(self):
        payload = {
            "first_name": "Different",
            "last_name": "Name",
            "email": "meron.alemu@example.com",  # already exists
            "date_of_birth": "1990-01-01",
            "gender": "F",
            "address": "Addis Ababa",
            "employee_id": "EMP-9199",
            "position": "Analyst",
            "salary": "50000",
        }
        response = self.client.post("/api/employees/", payload)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_employee_list_filters_active_by_default(self):
        # Soft-delete the existing employee
        self.employee.is_active = False
        self.employee.save()
        response = self.client.get("/api/employees/")
        ids = [row["id"] for row in response.data["results"]]
        self.assertNotIn(self.employee.id, ids)

    def test_show_all_includes_inactive_employees(self):
        self.employee.is_active = False
        self.employee.save()
        response = self.client.get("/api/employees/?all=true")
        ids = [row["id"] for row in response.data["results"]]
        self.assertIn(self.employee.id, ids)

    def test_csv_export_returns_file(self):
        response = self.client.get("/api/employees/export/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response["Content-Type"], "text/csv")
        self.assertIn("attachment", response["Content-Disposition"])

    def test_partial_update_patches_only_provided_fields(self):
        response = self.client.patch(
            f"/api/employees/{self.employee.id}/",
            {"position": "Senior Accountant"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.position, "Senior Accountant")
        # Email should be unchanged
        self.assertEqual(self.employee.email, "meron.alemu@example.com")


# ---------------------------------------------------------------------------
# Leave Workflow Tests
# ---------------------------------------------------------------------------


class LeaveWorkflowTests(APITestCase):
    def setUp(self):
        # The acting user is a manager with an employee record of their own;
        # the leave requester reports to them.
        self.manager_employee = Employee.objects.create(
            first_name="Tesfaye",
            last_name="Negash",
            email="tesfaye.negash@example.com",
            date_of_birth=date(1985, 2, 2),
            gender="M",
            address="Addis Ababa",
            employee_id="EMP-9200",
            position="HR Manager",
            salary=85000,
        )
        self.user = _user_with_role(
            "manager", "MANAGER", employee=self.manager_employee
        )
        self.client.force_authenticate(user=self.user)
        self.employee = Employee.objects.create(
            first_name="Hanna",
            last_name="Worku",
            email="hanna.worku@example.com",
            date_of_birth=date(1996, 9, 9),
            gender="F",
            address="Addis Ababa",
            employee_id="EMP-9201",
            position="HR Officer",
            salary=55000,
            manager=self.manager_employee,
        )
        self.leave = LeaveRequest.objects.create(
            employee=self.employee,
            leave_type="VL",
            start_date=_days_ago(-2),
            end_date=_days_ago(-5),
        )

    def test_days_count_is_inclusive(self):
        self.assertEqual(self.leave.days_count, 4)

    def test_approve_then_cancel(self):
        response = self.client.post(f"/api/leaves/{self.leave.id}/approve/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.leave.refresh_from_db()
        self.assertEqual(self.leave.status, "APPROVED")
        self.assertEqual(self.leave.reviewed_by, self.user)

        response = self.client.post(f"/api/leaves/{self.leave.id}/cancel/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.leave.refresh_from_db()
        self.assertEqual(self.leave.status, "CANCELLED")

    def test_cannot_approve_twice(self):
        self.leave.status = "APPROVED"
        self.leave.save()
        response = self.client.post(f"/api/leaves/{self.leave.id}/approve/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_reject_leave(self):
        response = self.client.post(f"/api/leaves/{self.leave.id}/reject/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.leave.refresh_from_db()
        self.assertEqual(self.leave.status, "REJECTED")

    def test_cannot_reject_already_rejected(self):
        self.leave.status = "REJECTED"
        self.leave.save()
        response = self.client.post(f"/api/leaves/{self.leave.id}/reject/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_leave_type_sick_does_not_affect_vacation_balance(self):
        LeaveRequest.objects.create(
            employee=self.employee,
            leave_type="SL",
            start_date=_days_ago(-1),
            end_date=_days_ago(-3),
            status="APPROVED",
        )
        # Sick leave should not count against vacation entitlement
        self.assertEqual(self.employee.annual_leave_used(), 0)


# ---------------------------------------------------------------------------
# Payslip Tests
# ---------------------------------------------------------------------------


class PayslipTests(APITestCase):
    def setUp(self):
        self.user = _user_with_role("payroll", "ADMIN")
        self.client.force_authenticate(user=self.user)
        self.employee = Employee.objects.create(
            first_name="Samuel",
            last_name="Getachew",
            email="samuel.getachew@example.com",
            date_of_birth=date(1988, 11, 2),
            gender="M",
            address="Addis Ababa",
            employee_id="EMP-9301",
            position="Financial Analyst",
            salary=96000,
        )

    def test_net_pay_derived_on_save(self):
        payslip = Payslip.objects.create(
            employee=self.employee,
            period_year=2026,
            period_month=8,
            basic_salary=8000,
            allowances=500,
            bonus=200,
            tax_deduction=1000,
            other_deductions=100,
        )
        self.assertEqual(str(payslip.net_pay), "7600.00")

    def test_bulk_generate_creates_payslips_for_active_employees(self):
        response = self.client.post(
            "/api/payslips/generate/", {"year": 2026, "month": 8}
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["created"], 1)
        self.assertTrue(
            Payslip.objects.filter(
                employee=self.employee, period_year=2026, period_month=8
            ).exists()
        )

    def test_generate_validates_month(self):
        response = self.client.post(
            "/api/payslips/generate/", {"year": 2026, "month": 13}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_generate_validates_month_zero(self):
        response = self.client.post(
            "/api/payslips/generate/", {"year": 2026, "month": 0}
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_gross_pay_property(self):
        payslip = Payslip.objects.create(
            employee=self.employee,
            period_year=2026,
            period_month=9,
            basic_salary=8000,
            allowances=1000,
            bonus=500,
        )
        # gross = basic + allowances + bonus
        self.assertEqual(float(payslip.gross_pay), 9500.0)

    def test_total_deductions_property(self):
        payslip = Payslip.objects.create(
            employee=self.employee,
            period_year=2026,
            period_month=10,
            basic_salary=8000,
            tax_deduction=800,
            other_deductions=200,
        )
        self.assertEqual(float(payslip.total_deductions), 1000.0)

    def test_payslip_csv_export(self):
        Payslip.objects.create(
            employee=self.employee,
            period_year=2026,
            period_month=7,
            basic_salary=8000,
        )
        response = self.client.get("/api/payslips/export/?year=2026&month=7")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response["Content-Type"], "text/csv")


# ---------------------------------------------------------------------------
# Attendance Tests
# ---------------------------------------------------------------------------


class AttendanceTests(APITestCase):
    def setUp(self):
        self.user = _user_with_role("hr", "HR")
        self.client.force_authenticate(user=self.user)
        self.employee = Employee.objects.create(
            first_name="Robel",
            last_name="Mulugeta",
            email="robel.mulugeta@example.com",
            date_of_birth=date(1997, 4, 18),
            gender="M",
            address="Addis Ababa",
            employee_id="EMP-9401",
            position="Sales Representative",
            salary=48000,
        )

    def test_late_arrival_auto_flagged(self):
        record = AttendanceRecord.objects.create(
            employee=self.employee,
            date=date.today(),
            status="PRESENT",
            check_in=time(9, 30),
        )
        self.assertEqual(record.status, "LATE")

    def test_on_time_arrival_stays_present(self):
        record = AttendanceRecord.objects.create(
            employee=self.employee,
            date=_days_ago(1),
            status="PRESENT",
            check_in=time(8, 45),
        )
        self.assertEqual(record.status, "PRESENT")

    def test_check_in_check_out_flow(self):
        record = AttendanceRecord.objects.create(
            employee=self.employee, date=date.today()
        )

        response = self.client.post(f"/api/attendance/{record.id}/check_out/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        response = self.client.post(f"/api/attendance/{record.id}/check_in/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        response = self.client.post(f"/api/attendance/{record.id}/check_in/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        response = self.client.post(f"/api/attendance/{record.id}/check_out/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_double_checkout_rejected(self):
        record = AttendanceRecord.objects.create(
            employee=self.employee,
            date=_days_ago(2),
            check_in=time(8, 0),
            check_out=time(17, 0),
        )
        response = self.client.post(f"/api/attendance/{record.id}/check_out/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_work_hours_computed_correctly(self):
        record = AttendanceRecord.objects.create(
            employee=self.employee,
            date=_days_ago(3),
            check_in=time(8, 0),
            check_out=time(16, 30),
        )
        self.assertEqual(record.work_hours, 8.5)

    def test_work_hours_none_when_no_checkout(self):
        record = AttendanceRecord.objects.create(
            employee=self.employee,
            date=_days_ago(4),
            check_in=time(9, 0),
        )
        self.assertIsNone(record.work_hours)

    def test_monthly_summary(self):
        today = date.today()
        AttendanceRecord.objects.create(
            employee=self.employee,
            date=today,
            status="PRESENT",
            check_in=time(8, 45),
            check_out=time(17, 0),
        )
        response = self.client.get(
            f"/api/attendance/summary/?year={today.year}&month={today.month}"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        summary = response.data["summary"]
        self.assertEqual(len(summary), 1)
        self.assertEqual(summary[0]["present"], 1)


# ---------------------------------------------------------------------------
# Performance Review Tests
# ---------------------------------------------------------------------------


class PerformanceReviewTests(APITestCase):
    def setUp(self):
        self.user = _user_with_role("lead", "MANAGER")
        self.client.force_authenticate(user=self.user)
        self.employee = Employee.objects.create(
            first_name="Kalkidan",
            last_name="Berhe",
            email="kalkidan.berhe@example.com",
            date_of_birth=date(1991, 6, 25),
            gender="F",
            address="Addis Ababa",
            employee_id="EMP-9501",
            position="UI/UX Designer",
            salary=84000,
        )
        self.emp_user = _user_with_role(
            "kalkidan_rev", "EMPLOYEE", employee=self.employee
        )
        self.review = PerformanceReview.objects.create(
            employee=self.employee,
            review_period="2026-Q3",
            productivity=5,
            quality=4,
            teamwork=5,
            communication=4,
            leadership=3,
        )

    def test_overall_rating_is_average(self):
        self.assertEqual(self.review.overall_rating, 4.2)
        self.assertEqual(self.review.rating_label, "Exceeds Expectations")

    def test_complete_then_acknowledge(self):
        response = self.client.post(
            f"/api/performance-reviews/{self.review.id}/complete/"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.review.refresh_from_db()
        self.assertEqual(self.review.status, "COMPLETED")
        self.assertEqual(self.review.reviewer, self.user)

        # Manager cannot acknowledge someone else's review
        mgr_ack = self.client.post(
            f"/api/performance-reviews/{self.review.id}/acknowledge/"
        )
        self.assertEqual(mgr_ack.status_code, status.HTTP_403_FORBIDDEN)

        # Evaluated employee acknowledges their own review
        self.client.force_authenticate(user=self.emp_user)
        response = self.client.post(
            f"/api/performance-reviews/{self.review.id}/acknowledge/"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.review.refresh_from_db()
        self.assertEqual(self.review.status, "ACKNOWLEDGED")

    def test_cannot_acknowledge_draft(self):
        self.client.force_authenticate(user=self.emp_user)
        response = self.client.post(
            f"/api/performance-reviews/{self.review.id}/acknowledge/"
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_summary_counts_completed_reviews(self):
        self.review.status = "COMPLETED"
        self.review.save()
        response = self.client.get("/api/performance-reviews/summary/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["total_reviews"], 1)
        self.assertEqual(response.data["average_overall_rating"], 4.2)

    def test_rating_label_outstanding(self):
        self.review.productivity = 5
        self.review.quality = 5
        self.review.teamwork = 5
        self.review.communication = 5
        self.review.leadership = 5
        self.review.save()
        self.assertEqual(self.review.overall_rating, 5.0)
        self.assertEqual(self.review.rating_label, "Outstanding")

    def test_rating_label_needs_improvement(self):
        self.review.productivity = 2
        self.review.quality = 2
        self.review.teamwork = 2
        self.review.communication = 2
        self.review.leadership = 2
        self.review.save()
        self.assertEqual(self.review.overall_rating, 2.0)
        self.assertEqual(self.review.rating_label, "Needs Improvement")


# ---------------------------------------------------------------------------
# Role Permission (RBAC) Tests
# ---------------------------------------------------------------------------


class RolePermissionTests(APITestCase):
    def setUp(self):
        self.department = Department.objects.create(name="Operations")
        self.admin = _user_with_role("admin_user", "ADMIN")
        self.manager_employee = Employee.objects.create(
            first_name="Abel",
            last_name="Kebede",
            email="abel.kebede@example.com",
            date_of_birth=date(1980, 1, 15),
            gender="M",
            address="Addis Ababa",
            employee_id="EMP-9600",
            department=self.department,
            position="Ops Manager",
            salary=90000,
        )
        self.manager = _user_with_role(
            "manager_user", "MANAGER", employee=self.manager_employee
        )
        self.staff_employee = Employee.objects.create(
            first_name="Sara",
            last_name="Haile",
            email="sara.haile@example.com",
            date_of_birth=date(1994, 4, 4),
            gender="F",
            address="Addis Ababa",
            employee_id="EMP-9601",
            department=self.department,
            position="Ops Officer",
            salary=50000,
            manager=self.manager_employee,
        )
        self.employee = _user_with_role(
            "employee_user", "EMPLOYEE", employee=self.staff_employee
        )

    def test_employee_cannot_create_employees(self):
        self.client.force_authenticate(user=self.employee)
        payload = {
            "first_name": "New",
            "last_name": "Person",
            "email": "new.person@example.com",
            "date_of_birth": "1990-01-01",
            "gender": "F",
            "address": "Addis Ababa",
            "employee_id": "EMP-9602",
            "position": "Intern",
            "salary": "30000",
        }
        response = self.client.post("/api/employees/", payload)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_employee_cannot_delete_departments(self):
        self.client.force_authenticate(user=self.employee)
        response = self.client.delete(f"/api/departments/{self.department.id}/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_manager_cannot_approve_unrelated_leave(self):
        other_manager_emp = Employee.objects.create(
            first_name="Tola",
            last_name="Gudeta",
            email="tola.gudeta@example.com",
            date_of_birth=date(1982, 8, 8),
            gender="M",
            address="Addis Ababa",
            employee_id="EMP-9603",
            position="Team Lead",
            salary=80000,
        )
        leave = LeaveRequest.objects.create(
            employee=other_manager_emp,
            leave_type="VL",
            start_date=_days_ago(-1),
            end_date=_days_ago(-2),
        )
        self.client.force_authenticate(user=self.manager)
        # The unrelated leave is invisible to this manager (queryset scope),
        # so the API correctly answers 404 rather than leaking existence.
        response = self.client.post(f"/api/leaves/{leave.id}/approve/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_manager_sees_only_own_and_direct_reports_leave(self):
        other_leave = LeaveRequest.objects.create(
            employee=Employee.objects.create(
                first_name="Other",
                last_name="Team",
                email="other.team@example.com",
                date_of_birth=date(1990, 1, 1),
                gender="F",
                address="Addis Ababa",
                employee_id="EMP-9604",
                position="Analyst",
                salary=60000,
            ),
            leave_type="SL",
            start_date=_days_ago(-1),
            end_date=_days_ago(-1),
        )
        own_leave = LeaveRequest.objects.create(
            employee=self.manager_employee,
            leave_type="VL",
            start_date=_days_ago(-3),
            end_date=_days_ago(-4),
        )
        report_leave = LeaveRequest.objects.create(
            employee=self.staff_employee,
            leave_type="VL",
            start_date=_days_ago(-5),
            end_date=_days_ago(-6),
        )
        self.client.force_authenticate(user=self.manager)
        response = self.client.get("/api/leaves/")
        ids = {row["id"] for row in response.data["results"]}
        self.assertIn(own_leave.id, ids)
        self.assertIn(report_leave.id, ids)
        self.assertNotIn(other_leave.id, ids)

    def test_employee_sees_only_own_leave(self):
        LeaveRequest.objects.create(
            employee=self.manager_employee,
            leave_type="VL",
            start_date=_days_ago(-3),
            end_date=_days_ago(-4),
        )
        own_leave = LeaveRequest.objects.create(
            employee=self.staff_employee,
            leave_type="SL",
            start_date=_days_ago(-1),
            end_date=_days_ago(-2),
        )
        self.client.force_authenticate(user=self.employee)
        response = self.client.get("/api/leaves/")
        ids = {row["id"] for row in response.data["results"]}
        self.assertEqual(ids, {own_leave.id})

    def test_payslip_scoping_for_employee(self):
        Payslip.objects.create(
            employee=self.manager_employee,
            period_year=2026,
            period_month=9,
            basic_salary=7500,
        )
        own_slip = Payslip.objects.create(
            employee=self.staff_employee,
            period_year=2026,
            period_month=9,
            basic_salary=4166,
        )
        self.client.force_authenticate(user=self.employee)
        response = self.client.get("/api/payslips/")
        ids = {row["id"] for row in response.data["results"]}
        self.assertEqual(ids, {own_slip.id})

    def test_me_endpoint_requires_linked_employee(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.get("/api/auth/me/")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_me_endpoint_returns_full_profile(self):
        LeaveRequest.objects.create(
            employee=self.staff_employee,
            leave_type="VL",
            start_date=_days_ago(-1),
            end_date=_days_ago(-2),
        )
        self.client.force_authenticate(user=self.employee)
        response = self.client.get("/api/auth/me/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["employee"]["id"], self.staff_employee.id)
        self.assertIn("leave_balance", response.data)
        self.assertIn("payslips", response.data)
        self.assertIn("employment_history", response.data)

    def test_hr_can_create_employees(self):
        hr = _user_with_role("hr_user", "HR")
        self.client.force_authenticate(user=hr)
        payload = {
            "first_name": "HR",
            "last_name": "Created",
            "email": "hr.created@example.com",
            "date_of_birth": "1990-01-01",
            "gender": "F",
            "address": "Addis Ababa",
            "employee_id": "EMP-9605",
            "position": "Analyst",
            "salary": "55000",
        }
        response = self.client.post("/api/employees/", payload)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_manager_can_create_employees(self):
        self.client.force_authenticate(user=self.manager)
        payload = {
            "first_name": "Manager",
            "last_name": "Created",
            "email": "manager.created@example.com",
            "date_of_birth": "1990-01-01",
            "gender": "M",
            "address": "Addis Ababa",
            "employee_id": "EMP-9606",
            "position": "Officer",
            "salary": "45000",
        }
        response = self.client.post("/api/employees/", payload)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_employee_cannot_see_other_employee_salary_and_bank(self):
        self.client.force_authenticate(user=self.employee)
        response = self.client.get(f"/api/employees/{self.manager_employee.id}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsNone(response.data["salary"])
        self.assertIsNone(response.data["monthly_salary"])
        self.assertIsNone(response.data["salary_monthly"])
        self.assertEqual(response.data["bank_account"], "")

    def test_employee_can_see_own_salary_and_bank(self):
        self.client.force_authenticate(user=self.employee)
        response = self.client.get(f"/api/employees/{self.staff_employee.id}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsNotNone(response.data["salary"])
        self.assertEqual(float(response.data["salary"]), 50000.0)

    def test_hr_can_see_all_employee_salaries(self):
        hr = _user_with_role("hr_inspector", "HR")
        self.client.force_authenticate(user=hr)
        response = self.client.get(f"/api/employees/{self.staff_employee.id}/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(float(response.data["salary"]), 50000.0)


# ---------------------------------------------------------------------------
# Leave Balance Tests
# ---------------------------------------------------------------------------


class LeaveBalanceTests(APITestCase):
    def setUp(self):
        self.admin = _user_with_role("balance_admin", "ADMIN")
        self.client.force_authenticate(user=self.admin)
        self.employee = Employee.objects.create(
            first_name="Balance",
            last_name="Tester",
            email="balance.tester@example.com",
            date_of_birth=date(1990, 6, 1),
            gender="F",
            address="Addis Ababa",
            employee_id="EMP-9700",
            position="Coordinator",
            salary=60000,
            annual_leave_days=10,
        )

    def test_leave_days_exclude_weekends(self):
        # 2026-01-05 is a Monday; span covers one weekend
        leave = LeaveRequest.objects.create(
            employee=self.employee,
            leave_type="VL",
            start_date=date(2026, 1, 5),
            end_date=date(2026, 1, 9),
        )
        self.assertEqual(leave.days_count, 5)
        self.assertEqual(leave.leave_days, 5)

        leave_weekend = LeaveRequest.objects.create(
            employee=self.employee,
            leave_type="VL",
            start_date=date(2026, 2, 6),
            end_date=date(2026, 2, 9),  # Fri to Mon
        )
        self.assertEqual(leave_weekend.days_count, 4)
        self.assertEqual(leave_weekend.leave_days, 2)

    def test_leave_days_exclude_holidays(self):
        Holiday.objects.create(name="Company Day", date=date(2026, 1, 6))
        leave = LeaveRequest.objects.create(
            employee=self.employee,
            leave_type="VL",
            start_date=date(2026, 1, 5),
            end_date=date(2026, 1, 9),
        )
        self.assertEqual(leave.leave_days, 4)

    def test_approval_rejects_insufficient_balance(self):
        leave = LeaveRequest.objects.create(
            employee=self.employee,
            leave_type="VL",
            start_date=date(2026, 3, 2),
            end_date=date(2026, 3, 20),
        )
        self.assertGreater(leave.leave_days, 10)
        response = self.client.post(f"/api/leaves/{leave.id}/approve/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        leave.refresh_from_db()
        self.assertEqual(leave.status, "PENDING")

    def test_remaining_balance_after_approval(self):
        leave = LeaveRequest.objects.create(
            employee=self.employee,
            leave_type="VL",
            start_date=date(2026, 3, 2),
            end_date=date(2026, 3, 6),
        )
        response = self.client.post(f"/api/leaves/{leave.id}/approve/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.annual_leave_used(), 5)
        self.assertEqual(self.employee.annual_leave_remaining, 5)


# ---------------------------------------------------------------------------
# Holiday API Tests
# ---------------------------------------------------------------------------


class HolidayAPITests(APITestCase):
    def setUp(self):
        self.admin = _user_with_role("holiday_admin", "ADMIN")
        self.employee_user = _user_with_role("holiday_employee", "EMPLOYEE")

    def test_employee_cannot_create_holiday(self):
        self.client.force_authenticate(user=self.employee_user)
        response = self.client.post(
            "/api/holidays/",
            {
                "name": "Audit Day",
                "date": "2026-12-16",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_admin_creates_and_duplicate_rejected(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.post(
            "/api/holidays/",
            {
                "name": "Founders Day",
                "date": "2026-12-16",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        response = self.client.post(
            "/api/holidays/",
            {
                "name": "Duplicate Day",
                "date": "2026-12-16",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_upcoming_holidays_endpoint(self):
        self.client.force_authenticate(user=self.employee_user)
        response = self.client.get("/api/holidays/upcoming/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_authenticated_user_can_list_holidays(self):
        self.client.force_authenticate(user=self.employee_user)
        response = self.client.get("/api/holidays/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)


# ---------------------------------------------------------------------------
# Employment History Tests
# ---------------------------------------------------------------------------


class EmploymentHistoryTests(APITestCase):
    def setUp(self):
        self.admin = _user_with_role("history_admin", "ADMIN")
        self.client.force_authenticate(user=self.admin)
        self.employee = Employee.objects.create(
            first_name="History",
            last_name="Maker",
            email="history.maker@example.com",
            date_of_birth=date(1988, 3, 3),
            gender="M",
            address="Addis Ababa",
            employee_id="EMP-9800",
            position="Developer",
            salary=70000,
        )

    def test_hire_event_seeded_on_api_create(self):
        payload = {
            "first_name": "Fresh",
            "last_name": "Hire",
            "email": "fresh.hire@example.com",
            "date_of_birth": "1992-02-02",
            "gender": "F",
            "address": "Addis Ababa",
            "employee_id": "EMP-9801",
            "position": "Analyst",
            "salary": "62000",
        }
        response = self.client.post("/api/employees/", payload)
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(
            EmploymentEvent.objects.filter(
                employee_id=response.data["id"], event_type="HIRED"
            ).exists()
        )

    def test_promotion_and_salary_events_recorded(self):
        response = self.client.patch(
            f"/api/employees/{self.employee.id}/",
            {"position": "Senior Developer", "salary": "85000"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        types = set(
            EmploymentEvent.objects.filter(employee=self.employee).values_list(
                "event_type", flat=True
            )
        )
        self.assertIn("PROMOTION", types)
        self.assertIn("SALARY_CHANGE", types)

    def test_exit_event_on_soft_delete(self):
        response = self.client.delete(f"/api/employees/{self.employee.id}/")
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertTrue(
            EmploymentEvent.objects.filter(
                employee=self.employee, event_type="EXIT"
            ).exists()
        )

    def test_transfer_event_recorded_on_department_change(self):
        dept2 = Department.objects.create(name="Marketing")
        response = self.client.patch(
            f"/api/employees/{self.employee.id}/",
            {"department": dept2.id},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(
            EmploymentEvent.objects.filter(
                employee=self.employee, event_type="TRANSFER"
            ).exists()
        )


# ---------------------------------------------------------------------------
# Notification Flow Tests
# ---------------------------------------------------------------------------


class NotificationFlowTests(APITestCase):
    def setUp(self):
        self.manager_employee = Employee.objects.create(
            first_name="Notif",
            last_name="Manager",
            email="notif.manager@example.com",
            date_of_birth=date(1979, 9, 9),
            gender="F",
            address="Addis Ababa",
            employee_id="EMP-9900",
            position="Director",
            salary=120000,
        )
        self.manager = _user_with_role(
            "notif_manager", "MANAGER", employee=self.manager_employee
        )
        self.staff_employee = Employee.objects.create(
            first_name="Notif",
            last_name="Staff",
            email="notif.staff@example.com",
            date_of_birth=date(1995, 5, 5),
            gender="F",
            address="Addis Ababa",
            employee_id="EMP-9901",
            position="Associate",
            salary=45000,
            manager=self.manager_employee,
        )
        self.staff = _user_with_role(
            "notif_staff", "EMPLOYEE", employee=self.staff_employee
        )

    def test_leave_submission_notifies_manager(self):
        self.client.force_authenticate(user=self.staff)
        response = self.client.post(
            "/api/leaves/",
            {
                "leave_type": "VL",
                "start_date": str(_days_ago(-3)),
                "end_date": str(_days_ago(-5)),
            },
        )
        self.assertIn(
            response.status_code, {status.HTTP_201_CREATED, status.HTTP_200_OK}
        )
        self.assertTrue(Notification.objects.filter(recipient=self.manager).exists())

    def test_leave_decision_notifies_employee(self):
        leave = LeaveRequest.objects.create(
            employee=self.staff_employee,
            leave_type="VL",
            start_date=_days_ago(-1),
            end_date=_days_ago(-2),
        )
        self.client.force_authenticate(user=self.manager)
        self.client.post(f"/api/leaves/{leave.id}/approve/")
        self.assertTrue(Notification.objects.filter(recipient=self.staff).exists())

    def test_unread_count_and_mark_all_read(self):
        Notification.objects.create(recipient=self.staff, verb="Hello")
        Notification.objects.create(recipient=self.staff, verb="Again")
        self.client.force_authenticate(user=self.staff)
        response = self.client.get("/api/notifications/unread_count/")
        self.assertEqual(response.data["unread"], 2)
        response = self.client.post("/api/notifications/mark_all_read/")
        self.assertEqual(response.data["marked"], 2)
        response = self.client.get("/api/notifications/unread_count/")
        self.assertEqual(response.data["unread"], 0)


# ---------------------------------------------------------------------------
# Security Tests
# ---------------------------------------------------------------------------


class SecurityTests(APITestCase):
    """
    Tests covering security-sensitive behaviour:
    - Unauthenticated access is denied across all endpoints
    - Tokens are blacklisted after logout
    - Login with wrong password is rejected
    - No information disclosure on 404 for other users' resources
    """

    def setUp(self):
        self.user = User.objects.create_user(
            username="sectest", password="strongPass99!"
        )
        UserProfile.objects.create(user=self.user, role="EMPLOYEE")

    def test_login_with_invalid_credentials_rejected(self):
        response = self.client.post(
            "/api/auth/login/",
            {"username": "sectest", "password": "wrongpassword"},
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_login_with_correct_credentials_returns_tokens(self):
        response = self.client.post(
            "/api/auth/login/",
            {"username": "sectest", "password": "strongPass99!"},
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("access", response.data)
        self.assertIn("refresh", response.data)

    def test_logout_blacklists_refresh_token(self):
        # Get tokens
        login = self.client.post(
            "/api/auth/login/",
            {"username": "sectest", "password": "strongPass99!"},
        )
        refresh = login.data["refresh"]
        self.client.force_authenticate(user=self.user)

        # Logout
        response = self.client.post("/api/auth/logout/", {"refresh": refresh})
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Try using the blacklisted refresh token
        self.client.force_authenticate(user=None)
        response = self.client.post("/api/auth/token/refresh/", {"refresh": refresh})
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_logout_requires_refresh_token(self):
        self.client.force_authenticate(user=self.user)
        response = self.client.post("/api/auth/logout/", {})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_unauthenticated_cannot_access_employee_list(self):
        response = self.client.get("/api/employees/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_unauthenticated_cannot_access_leaves(self):
        response = self.client.get("/api/leaves/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_unauthenticated_cannot_access_payslips(self):
        response = self.client.get("/api/payslips/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_unauthenticated_cannot_access_notifications(self):
        response = self.client.get("/api/notifications/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_inactive_user_login_rejected(self):
        self.user.is_active = False
        self.user.save()
        response = self.client.post(
            "/api/auth/login/",
            {"username": "sectest", "password": "strongPass99!"},
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_get_client_ip_prioritizes_real_ip_and_handles_forwarded_for(self):
        from unittest.mock import MagicMock

        from employees.views import get_client_ip

        req = MagicMock()
        req.META = {
            "HTTP_X_REAL_IP": "203.0.113.195",
            "HTTP_X_FORWARDED_FOR": "198.51.100.1, 203.0.113.195",
            "REMOTE_ADDR": "127.0.0.1",
        }
        self.assertEqual(get_client_ip("login", req), "203.0.113.195")

        # When X-Real-IP is absent, last entry of X-Forwarded-For is returned (untrusted proxy hop)
        req.META = {
            "HTTP_X_FORWARDED_FOR": "spoofed.ip.1.1, 198.51.100.42",
            "REMOTE_ADDR": "127.0.0.1",
        }
        self.assertEqual(get_client_ip("login", req), "198.51.100.42")

        # Fallback to REMOTE_ADDR
        req.META = {"REMOTE_ADDR": "192.0.2.1"}
        self.assertEqual(get_client_ip("login", req), "192.0.2.1")


# ---------------------------------------------------------------------------
# Serializer Validation Tests
# ---------------------------------------------------------------------------


class SerializerValidationTests(APITestCase):
    """Tests that serializers reject invalid data before hitting the DB."""

    def setUp(self):
        self.user = _user_with_role("val_admin", "ADMIN")
        self.client.force_authenticate(user=self.user)
        self.department = Department.objects.create(name="Validation Dept")
        self.employee = _make_employee(
            "EMP-V001", department=self.department, email="val.emp@example.com"
        )

    def test_leave_end_before_start_rejected(self):
        response = self.client.post(
            "/api/leaves/",
            {
                "employee": self.employee.id,
                "leave_type": "VL",
                "start_date": "2026-05-10",
                "end_date": "2026-05-05",  # before start
            },
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_attendance_checkout_before_checkin_rejected(self):
        response = self.client.post(
            "/api/attendance/",
            {
                "employee": self.employee.id,
                "date": str(date.today()),
                "check_in": "17:00:00",
                "check_out": "08:00:00",  # before check-in
            },
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_payslip_month_out_of_range_rejected(self):
        response = self.client.post(
            "/api/payslips/",
            {
                "employee": self.employee.id,
                "period_year": 2026,
                "period_month": 0,  # invalid
                "basic_salary": "5000",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_duplicate_attendance_date_rejected(self):
        AttendanceRecord.objects.create(employee=self.employee, date=date.today())
        response = self.client.post(
            "/api/attendance/",
            {
                "employee": self.employee.id,
                "date": str(date.today()),
            },
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_duplicate_payslip_period_rejected(self):
        Payslip.objects.create(
            employee=self.employee,
            period_year=2026,
            period_month=6,
            basic_salary=5000,
        )
        response = self.client.post(
            "/api/payslips/",
            {
                "employee": self.employee.id,
                "period_year": 2026,
                "period_month": 6,
                "basic_salary": "5000",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


# ---------------------------------------------------------------------------
# Health Check Tests
# ---------------------------------------------------------------------------


class HealthCheckTests(APITestCase):
    """Verify the /health/ endpoint is available without authentication."""

    def test_health_check_returns_200(self):
        # No authentication needed — it's a public liveness probe
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_health_check_returns_json(self):
        response = self.client.get("/health/")
        self.assertEqual(response["Content-Type"], "application/json")
        data = response.json()
        self.assertEqual(data["status"], "healthy")
        self.assertIn("timestamp", data)

    def test_health_check_unauthenticated(self):
        # Must work without any auth header
        self.client.force_authenticate(user=None)
        response = self.client.get("/health/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)


# ---------------------------------------------------------------------------
# Integration Tests (full request → model → response cycles)
# ---------------------------------------------------------------------------


class IntegrationTests(APITestCase):
    """
    End-to-end tests that exercise multiple components together:
    create employee → submit leave → approve → check balance → generate payslip
    """

    def setUp(self):
        self.dept = Department.objects.create(name="Integration Dept")
        self.manager_emp = _make_employee(
            "INT-M001",
            email="int.manager@example.com",
            department=self.dept,
        )
        self.manager_user = _user_with_role(
            "int_manager", "ADMIN", employee=self.manager_emp
        )
        self.client.force_authenticate(user=self.manager_user)

    def test_full_employee_lifecycle(self):
        """Create → read → update → soft-delete → restore employee."""
        # Create
        payload = {
            "first_name": "Integration",
            "last_name": "Test",
            "email": "integration.test@example.com",
            "date_of_birth": "1992-06-15",
            "gender": "F",
            "address": "Addis Ababa",
            "employee_id": "INT-E001",
            "department": self.dept.id,
            "position": "Tester",
            "salary": "72000",
        }
        create_resp = self.client.post("/api/employees/", payload)
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED)
        emp_id = create_resp.data["id"]
        self.assertEqual(str(create_resp.data["monthly_salary"]), "6000.00")

        # Read (while active)
        get_resp = self.client.get(f"/api/employees/{emp_id}/")
        self.assertEqual(get_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(get_resp.data["email"], "integration.test@example.com")

        # Update (promotion)
        patch_resp = self.client.patch(
            f"/api/employees/{emp_id}/",
            {"position": "Senior Tester", "salary": "84000"},
        )
        self.assertEqual(patch_resp.status_code, status.HTTP_200_OK)
        self.assertTrue(
            EmploymentEvent.objects.filter(
                employee_id=emp_id, event_type="PROMOTION"
            ).exists()
        )

        # Soft-delete — employee is hidden from active queryset after this
        del_resp = self.client.delete(f"/api/employees/{emp_id}/")
        self.assertEqual(del_resp.status_code, status.HTTP_204_NO_CONTENT)
        emp = Employee.objects.get(pk=emp_id)
        self.assertFalse(emp.is_active)

        # Verify 404 on regular GET (soft-deleted employees are hidden — by design)
        hidden_resp = self.client.get(f"/api/employees/{emp_id}/")
        self.assertEqual(hidden_resp.status_code, status.HTTP_404_NOT_FOUND)

        # Restore
        restore_resp = self.client.post(f"/api/employees/{emp_id}/restore/")
        self.assertEqual(restore_resp.status_code, status.HTTP_200_OK)
        emp.refresh_from_db()
        self.assertTrue(emp.is_active)

        # GET should work again after restore
        get_again = self.client.get(f"/api/employees/{emp_id}/")
        self.assertEqual(get_again.status_code, status.HTTP_200_OK)

    def test_leave_approval_deducts_balance(self):
        """Submit leave → approve → verify remaining balance."""
        emp = _make_employee(
            "INT-E002",
            email="int.leave@example.com",
            annual_leave_days=10,
        )

        # Submit a 5-working-day leave (Mon–Fri, 2026-03-02 to 2026-03-06)
        leave_resp = self.client.post(
            "/api/leaves/",
            {
                "employee": emp.id,
                "leave_type": "VL",
                "start_date": "2026-03-02",
                "end_date": "2026-03-06",
            },
        )
        self.assertIn(
            leave_resp.status_code,
            {status.HTTP_200_OK, status.HTTP_201_CREATED},
        )
        leave_id = leave_resp.data["id"]

        # Approve
        approve_resp = self.client.post(f"/api/leaves/{leave_id}/approve/")
        self.assertEqual(approve_resp.status_code, status.HTTP_200_OK)

        # Verify balance
        emp.refresh_from_db()
        self.assertEqual(emp.annual_leave_remaining, 5)

    def test_payroll_generation_integration(self):
        """Generate payroll → verify payslip created with correct basic salary."""
        emp = _make_employee(
            "INT-E003",
            email="int.payroll@example.com",
            salary=120000,
        )
        emp.refresh_from_db()
        expected_monthly = emp.salary_monthly

        gen_resp = self.client.post(
            "/api/payslips/generate/", {"year": 2025, "month": 12}
        )
        self.assertEqual(gen_resp.status_code, status.HTTP_200_OK)

        payslip = Payslip.objects.get(employee=emp, period_year=2025, period_month=12)
        self.assertEqual(payslip.basic_salary, expected_monthly)


# ---------------------------------------------------------------------------
# Deployment Configuration Tests
# ---------------------------------------------------------------------------


class DeploymentConfigTests(APITestCase):
    """Verify critical settings and middleware required for production deployment."""

    def test_csrf_trusted_origins_configured(self):
        from django.conf import settings

        self.assertTrue(hasattr(settings, "CSRF_TRUSTED_ORIGINS"))
        self.assertIsInstance(settings.CSRF_TRUSTED_ORIGINS, (list, tuple))
        self.assertTrue(len(settings.CSRF_TRUSTED_ORIGINS) > 0)

    def test_whitenoise_middleware_configured(self):
        from django.conf import settings

        self.assertIn(
            "whitenoise.middleware.WhiteNoiseMiddleware",
            settings.MIDDLEWARE,
        )

    def test_staticfiles_storage_configured(self):
        from django.conf import settings

        self.assertTrue(hasattr(settings, "STORAGES"))
        self.assertIn("staticfiles", settings.STORAGES)
        backend = settings.STORAGES["staticfiles"].get("BACKEND", "")
        self.assertIn("whitenoise", backend.lower())

    def test_media_files_configured(self):
        from django.conf import settings

        self.assertEqual(settings.MEDIA_URL, "/media/")
        self.assertTrue(str(settings.MEDIA_ROOT).endswith("media"))

    def test_health_check_reverse_url(self):
        from django.urls import reverse

        url = reverse("health_check")
        self.assertEqual(url, "/health/")
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json()["status"], "healthy")
        self.assertEqual(response.json()["database"], "connected")

    def test_health_check_database_unhealthy(self):
        from django.db import OperationalError
        from django.urls import reverse

        with patch(
            "django.db.connection.ensure_connection",
            side_effect=OperationalError("Connection failed"),
        ):
            response = self.client.get(reverse("health_check"))
            self.assertEqual(response.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
            self.assertEqual(response.json()["status"], "unhealthy")
            self.assertEqual(response.json()["database"], "unavailable")

    def test_health_check_payload_timestamp_format(self):
        from datetime import datetime

        from django.urls import reverse

        response = self.client.get(reverse("health_check"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ts_str = response.json().get("timestamp")
        self.assertIsNotNone(ts_str)
        # Verify timestamp can be parsed as a valid ISO datetime
        parsed = datetime.fromisoformat(ts_str)
        self.assertIsNotNone(parsed)

    def test_upload_memory_limits_configured(self):
        from django.conf import settings

        self.assertEqual(settings.DATA_UPLOAD_MAX_MEMORY_SIZE, 15 * 1024 * 1024)
        self.assertEqual(settings.FILE_UPLOAD_MAX_MEMORY_SIZE, 15 * 1024 * 1024)

    def test_cache_configuration_and_redis_support(self):
        import redis
        from django.conf import settings
        from django.core.cache.backends.redis import RedisCache

        self.assertEqual(settings.RATELIMIT_USE_CACHE, "default")
        self.assertTrue(issubclass(RedisCache, object))
        self.assertTrue(hasattr(redis, "__version__"))
        self.assertIn("default", settings.CACHES)

    def test_backup_and_restore_scripts_exist_and_executable(self):
        import os

        from django.conf import settings

        scripts = [
            settings.BASE_DIR / "scripts" / "backup_db.sh",
            settings.BASE_DIR / "scripts" / "restore_db.sh",
            settings.BASE_DIR / "scripts" / "backup_entrypoint.sh",
        ]
        for script_path in scripts:
            self.assertTrue(script_path.exists(), f"Missing script: {script_path}")
            self.assertTrue(
                os.access(script_path, os.X_OK),
                f"Script is not executable: {script_path}",
            )
            content = script_path.read_text()
            self.assertTrue(content.startswith("#!"))

    def test_backup_and_restore_scripts_cli_help(self):
        import subprocess

        from django.conf import settings

        for script_name in ["backup_db.sh", "restore_db.sh"]:
            script_path = str(settings.BASE_DIR / "scripts" / script_name)
            res = subprocess.run(
                [script_path, "--help"],
                capture_output=True,
                text=True,
                timeout=5,
            )
            self.assertEqual(res.returncode, 0)
            self.assertIn("Usage:", res.stdout)


# ---------------------------------------------------------------------------
# Employee Document Permission Tests
# ---------------------------------------------------------------------------

_TEMP_MEDIA_ROOT = tempfile.mkdtemp()


@override_settings(MEDIA_ROOT=_TEMP_MEDIA_ROOT)
class EmployeeDocumentPermissionTests(APITestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(_TEMP_MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.hr_user = _user_with_role("hr_doc_officer", "HR")
        self.emp1 = Employee.objects.create(
            first_name="Dawit",
            last_name="Tadesse",
            email="dawit.tadesse@example.com",
            date_of_birth=date(1992, 3, 10),
            gender="M",
            address="Addis Ababa",
            employee_id="EMP-9701",
            position="Engineer",
            salary=60000,
        )
        self.user1 = _user_with_role("user_emp1", "EMPLOYEE", employee=self.emp1)

        self.emp2 = Employee.objects.create(
            first_name="Hellen",
            last_name="Mulugeta",
            email="hellen.mulugeta@example.com",
            date_of_birth=date(1993, 7, 20),
            gender="F",
            address="Addis Ababa",
            employee_id="EMP-9702",
            position="Designer",
            salary=65000,
        )
        self.user2 = _user_with_role("user_emp2", "EMPLOYEE", employee=self.emp2)

        self.doc1 = EmployeeDocument.objects.create(
            employee=self.emp1,
            document_type="CONTRACT",
            title="Employment Contract Dawit",
            uploaded_by=self.hr_user,
        )
        self.doc2 = EmployeeDocument.objects.create(
            employee=self.emp2,
            document_type="ID",
            title="Passport Copy Hellen",
            uploaded_by=self.hr_user,
        )

    def test_employee_can_only_see_own_documents(self):
        self.client.force_authenticate(user=self.user1)
        response = self.client.get("/api/documents/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids = [d["id"] for d in response.data.get("results", response.data)]
        self.assertIn(self.doc1.id, ids)
        self.assertNotIn(self.doc2.id, ids)

    def test_employee_cannot_delete_other_employee_document(self):
        self.client.force_authenticate(user=self.user1)
        response = self.client.delete(f"/api/documents/{self.doc2.id}/")
        # Should be 404 (because not in queryset) or 403
        self.assertIn(
            response.status_code, [status.HTTP_404_NOT_FOUND, status.HTTP_403_FORBIDDEN]
        )
        self.assertTrue(EmployeeDocument.objects.filter(id=self.doc2.id).exists())

    def test_hr_can_see_and_delete_any_document(self):
        self.client.force_authenticate(user=self.hr_user)
        response = self.client.get("/api/documents/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids = [d["id"] for d in response.data.get("results", response.data)]
        self.assertIn(self.doc1.id, ids)
        self.assertIn(self.doc2.id, ids)

        delete_resp = self.client.delete(f"/api/documents/{self.doc1.id}/")
        self.assertEqual(delete_resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(EmployeeDocument.objects.filter(id=self.doc1.id).exists())

    def test_employee_can_download_own_document_with_security_headers(self):
        from django.core.files.base import ContentFile

        self.doc1.file.save(
            "contract.pdf", ContentFile(b"%PDF-1.4 test contract content")
        )
        self.client.force_authenticate(user=self.user1)
        response = self.client.get(f"/api/documents/{self.doc1.id}/download/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertIn("inline", response.headers.get("Content-Disposition", ""))

    def test_employee_cannot_download_other_employee_document(self):
        from django.core.files.base import ContentFile

        self.doc2.file.save("passport.pdf", ContentFile(b"%PDF-1.4 sensitive passport"))
        self.client.force_authenticate(user=self.user1)
        response = self.client.get(f"/api/documents/{self.doc2.id}/download/")
        self.assertIn(
            response.status_code, [status.HTTP_404_NOT_FOUND, status.HTTP_403_FORBIDDEN]
        )

    def test_unauthenticated_cannot_download_document(self):
        from django.core.files.base import ContentFile

        self.doc1.file.save("contract.pdf", ContentFile(b"%PDF-1.4 sample content"))
        self.client.logout()
        response = self.client.get(f"/api/documents/{self.doc1.id}/download/")
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class PayslipPermissionTests(APITestCase):
    def setUp(self):
        self.hr_user = _user_with_role("hr_payroll", "HR")
        self.emp = Employee.objects.create(
            first_name="Abebe",
            last_name="Bikila",
            email="abebe.b@example.com",
            date_of_birth=date(1990, 1, 1),
            gender="M",
            address="Addis Ababa",
            employee_id="EMP-9901",
            position="Runner",
            salary=70000,
        )
        self.emp_user = _user_with_role("emp_user_pay", "EMPLOYEE", employee=self.emp)
        self.payslip = Payslip.objects.create(
            employee=self.emp,
            period_year=2026,
            period_month=7,
            basic_salary=5000,
        )

    def test_employee_cannot_generate_payroll(self):
        self.client.force_authenticate(user=self.emp_user)
        response = self.client.post(
            "/api/payslips/generate/", {"year": 2026, "month": 7}
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_employee_cannot_create_payslip(self):
        self.client.force_authenticate(user=self.emp_user)
        response = self.client.post(
            "/api/payslips/",
            {
                "employee": self.emp.id,
                "period_year": 2026,
                "period_month": 9,
                "basic_salary": 99999,
            },
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_employee_cannot_access_payroll_summary(self):
        self.client.force_authenticate(user=self.emp_user)
        response = self.client.get("/api/payslips/summary/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class HolidayPermissionTests(APITestCase):
    def setUp(self):
        self.manager_user = _user_with_role("manager_hol", "MANAGER")
        self.hr_user = _user_with_role("hr_hol", "HR")
        self.holiday = Holiday.objects.create(
            name="New Year",
            date=date(2027, 1, 1),
        )

    def test_manager_cannot_create_or_modify_holiday(self):
        self.client.force_authenticate(user=self.manager_user)
        response = self.client.post(
            "/api/holidays/",
            {"name": "Manager Day", "date": "2027-02-01"},
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        delete_resp = self.client.delete(f"/api/holidays/{self.holiday.id}/")
        self.assertEqual(delete_resp.status_code, status.HTTP_403_FORBIDDEN)

    def test_hr_can_create_holiday(self):
        self.client.force_authenticate(user=self.hr_user)
        response = self.client.post(
            "/api/holidays/",
            {"name": "HR Day", "date": "2027-05-01"},
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)


class PerformanceReviewPermissionTests(APITestCase):
    def setUp(self):
        self.manager = _user_with_role("mgr_rev", "MANAGER")
        self.emp1 = Employee.objects.create(
            first_name="Almaz",
            last_name="Ayana",
            email="almaz.a@example.com",
            date_of_birth=date(1992, 3, 5),
            gender="F",
            address="Addis Ababa",
            employee_id="EMP-9902",
            position="Engineer",
            salary=80000,
        )
        self.emp1_user = _user_with_role("emp1_rev", "EMPLOYEE", employee=self.emp1)

        self.emp2 = Employee.objects.create(
            first_name="Derartu",
            last_name="Tulu",
            email="derartu.t@example.com",
            date_of_birth=date(1989, 4, 15),
            gender="F",
            address="Addis Ababa",
            employee_id="EMP-9903",
            position="Manager",
            salary=85000,
        )
        self.emp2_user = _user_with_role("emp2_rev", "EMPLOYEE", employee=self.emp2)

        self.review1 = PerformanceReview.objects.create(
            employee=self.emp1,
            review_period="2026-Q1",
            productivity=5,
            quality=5,
            teamwork=5,
            communication=5,
            leadership=5,
            status="DRAFT",
        )

    def test_employee_cannot_complete_review(self):
        self.client.force_authenticate(user=self.emp1_user)
        response = self.client.post(
            f"/api/performance-reviews/{self.review1.id}/complete/"
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_manager_cannot_complete_own_review(self):
        mgr_emp = Employee.objects.create(
            first_name="Manager",
            last_name="Reviewee",
            email="mgr.rev@example.com",
            date_of_birth=date(1985, 1, 1),
            gender="M",
            address="Addis Ababa",
            employee_id="EMP-9904",
            position="Lead Manager",
            salary=95000,
        )
        mgr_user = _user_with_role("mgr_self_rev", "MANAGER", employee=mgr_emp)
        mgr_review = PerformanceReview.objects.create(
            employee=mgr_emp,
            review_period="2026-Q1",
            productivity=5,
            quality=5,
            teamwork=5,
            communication=5,
            leadership=5,
            status="DRAFT",
        )
        self.client.force_authenticate(user=mgr_user)
        response = self.client.post(
            f"/api/performance-reviews/{mgr_review.id}/complete/"
        )
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn("cannot complete your own", response.data["detail"])

    def test_employee_cannot_acknowledge_other_employee_review(self):
        self.review1.status = "COMPLETED"
        self.review1.reviewer = self.manager
        self.review1.save()

        # Employee 2 attempts to acknowledge Employee 1's review
        self.client.force_authenticate(user=self.emp2_user)
        response = self.client.post(
            f"/api/performance-reviews/{self.review1.id}/acknowledge/"
        )
        self.assertIn(
            response.status_code, [status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND]
        )

    def test_employee_can_acknowledge_own_review(self):
        self.review1.status = "COMPLETED"
        self.review1.reviewer = self.manager
        self.review1.save()

        self.client.force_authenticate(user=self.emp1_user)
        response = self.client.post(
            f"/api/performance-reviews/{self.review1.id}/acknowledge/"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.review1.refresh_from_db()
        self.assertEqual(self.review1.status, "ACKNOWLEDGED")

    def test_employee_cannot_access_review_summary(self):
        self.client.force_authenticate(user=self.emp1_user)
        response = self.client.get("/api/performance-reviews/summary/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)


class LeaveBusinessLogicTests(APITestCase):
    def setUp(self):
        self.hr = _user_with_role("hr_leave_logic", "HR")
        self.emp = Employee.objects.create(
            first_name="Tirunesh",
            last_name="Dibaba",
            email="tirunesh.d@example.com",
            date_of_birth=date(1985, 10, 1),
            gender="F",
            address="Addis Ababa",
            employee_id="EMP-9920",
            position="Athlete",
            salary=90000,
            annual_leave_days=30,
        )
        self.emp_user = _user_with_role("emp_logic_user", "EMPLOYEE", employee=self.emp)

    def test_overlapping_leave_request_rejected(self):
        self.client.force_authenticate(user=self.emp_user)
        # Create initial leave request
        LeaveRequest.objects.create(
            employee=self.emp,
            leave_type="VL",
            start_date=date(2027, 4, 1),
            end_date=date(2027, 4, 10),
            status="PENDING",
        )

        # Attempt to create overlapping leave request via API
        response = self.client.post(
            "/api/leaves/",
            {
                "employee": self.emp.id,
                "leave_type": "VL",
                "start_date": "2027-04-05",
                "end_date": "2027-04-12",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(
            any(
                "overlapping" in str(msg).lower()
                for msg in response.data.get("non_field_errors", [])
            )
        )

    def test_overlapping_with_approved_leave_rejected(self):
        self.client.force_authenticate(user=self.emp_user)
        LeaveRequest.objects.create(
            employee=self.emp,
            leave_type="VL",
            start_date=date(2027, 7, 1),
            end_date=date(2027, 7, 10),
            status="APPROVED",
        )
        response = self.client.post(
            "/api/leaves/",
            {
                "employee": self.emp.id,
                "leave_type": "VL",
                "start_date": "2027-07-05",
                "end_date": "2027-07-15",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_overlap_allowed_with_cancelled_or_rejected_leave(self):
        self.client.force_authenticate(user=self.emp_user)
        LeaveRequest.objects.create(
            employee=self.emp,
            leave_type="VL",
            start_date=date(2027, 8, 1),
            end_date=date(2027, 8, 10),
            status="CANCELLED",
        )
        response = self.client.post(
            "/api/leaves/",
            {
                "employee": self.emp.id,
                "leave_type": "VL",
                "start_date": "2027-08-02",
                "end_date": "2027-08-06",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_non_overlapping_leave_succeeds(self):
        self.client.force_authenticate(user=self.emp_user)
        LeaveRequest.objects.create(
            employee=self.emp,
            leave_type="VL",
            start_date=date(2027, 4, 1),
            end_date=date(2027, 4, 10),
            status="PENDING",
        )

        # Non-overlapping window
        response = self.client.post(
            "/api/leaves/",
            {
                "employee": self.emp.id,
                "leave_type": "VL",
                "start_date": "2027-05-01",
                "end_date": "2027-05-05",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_weekend_only_leave_request_rejected(self):
        self.client.force_authenticate(user=self.emp_user)
        # 2027-04-03 (Sat) to 2027-04-04 (Sun)
        response = self.client.post(
            "/api/leaves/",
            {
                "employee": self.emp.id,
                "leave_type": "VL",
                "start_date": "2027-04-03",
                "end_date": "2027-04-04",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(
            any(
                "0 working days" in str(msg).lower()
                for msg in response.data.get("non_field_errors", [])
            )
        )

    def test_holiday_only_leave_request_rejected(self):
        Holiday.objects.create(
            name="Test National Holiday",
            date=date(2027, 6, 2),
            description="National Holiday",
        )
        self.client.force_authenticate(user=self.emp_user)
        response = self.client.post(
            "/api/leaves/",
            {
                "employee": self.emp.id,
                "leave_type": "VL",
                "start_date": "2027-06-02",
                "end_date": "2027-06-02",
            },
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(
            any(
                "0 working days" in str(msg).lower()
                for msg in response.data.get("non_field_errors", [])
            )
        )

    def test_cannot_cancel_past_leave(self):
        past_leave = LeaveRequest.objects.create(
            employee=self.emp,
            leave_type="VL",
            start_date=date(2026, 1, 10),
            end_date=date(2026, 1, 15),
            status="APPROVED",
        )

        self.client.force_authenticate(user=self.emp_user)
        response = self.client.post(f"/api/leaves/{past_leave.id}/cancel/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("cannot be cancelled", response.data["detail"])
        past_leave.refresh_from_db()
        self.assertEqual(past_leave.status, "APPROVED")

    def test_cannot_cancel_leave_starting_today(self):
        from django.utils import timezone

        today = timezone.now().date()
        current_leave = LeaveRequest.objects.create(
            employee=self.emp,
            leave_type="VL",
            start_date=today,
            end_date=today + timedelta(days=3),
            status="APPROVED",
        )

        self.client.force_authenticate(user=self.emp_user)
        response = self.client.post(f"/api/leaves/{current_leave.id}/cancel/")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("cannot be cancelled", response.data["detail"])
        current_leave.refresh_from_db()
        self.assertEqual(current_leave.status, "APPROVED")

    def test_hr_can_cancel_past_leave(self):
        past_leave = LeaveRequest.objects.create(
            employee=self.emp,
            leave_type="VL",
            start_date=date(2026, 1, 12),
            end_date=date(2026, 1, 16),
            status="APPROVED",
        )
        initial_used = self.emp.annual_leave_used()
        self.assertGreater(initial_used, 0)

        self.client.force_authenticate(user=self.hr)
        response = self.client.post(f"/api/leaves/{past_leave.id}/cancel/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        past_leave.refresh_from_db()
        self.assertEqual(past_leave.status, "CANCELLED")
        self.assertEqual(self.emp.annual_leave_used(), 0)


class AttendancePunchTests(APITestCase):
    def setUp(self):
        self.emp = Employee.objects.create(
            first_name="Kenenisa",
            last_name="Bekele",
            email="kenenisa.b@example.com",
            date_of_birth=date(1982, 6, 13),
            gender="M",
            address="Addis Ababa",
            employee_id="EMP-9930",
            position="Champion",
            salary=95000,
        )
        self.emp_user = _user_with_role("emp_punch_user", "EMPLOYEE", employee=self.emp)
        self.manager_user = _user_with_role("mgr_punch_user", "MANAGER")

    def test_employee_punch_in_and_punch_out_flow(self):
        self.client.force_authenticate(user=self.emp_user)

        # 1. First punch creates record and records check-in
        resp1 = self.client.post("/api/attendance/punch/")
        self.assertIn(resp1.status_code, [status.HTTP_200_OK, status.HTTP_201_CREATED])
        self.assertIsNotNone(resp1.data["check_in"])
        self.assertIsNone(resp1.data["check_out"])

        # 2. Second punch auto-detects check-in exists and records check-out
        resp2 = self.client.post("/api/attendance/punch/")
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        self.assertIsNotNone(resp2.data["check_out"])

        # 3. Third punch rejected (already checked out)
        resp3 = self.client.post("/api/attendance/punch/")
        self.assertEqual(resp3.status_code, status.HTTP_400_BAD_REQUEST)

    def test_manager_can_punch_for_employee(self):
        self.client.force_authenticate(user=self.manager_user)
        resp = self.client.post(
            "/api/attendance/punch/",
            {"employee": self.emp.id, "action": "check_in"},
        )
        self.assertIn(resp.status_code, [status.HTTP_200_OK, status.HTTP_201_CREATED])
        self.assertIsNotNone(resp.data["check_in"])

    def test_employee_cannot_delete_attendance_record(self):
        record = AttendanceRecord.objects.create(
            employee=self.emp,
            date=date(2026, 3, 1),
            status="PRESENT",
        )
        self.client.force_authenticate(user=self.emp_user)
        response = self.client.delete(f"/api/attendance/{record.id}/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_dedicated_punch_in_and_punch_out_endpoints(self):
        self.client.force_authenticate(user=self.emp_user)

        resp1 = self.client.post("/api/attendance/punch_in/")
        self.assertIn(resp1.status_code, [status.HTTP_200_OK, status.HTTP_201_CREATED])
        self.assertIsNotNone(resp1.data["check_in"])
        self.assertIsNone(resp1.data["check_out"])

        resp1_dup = self.client.post("/api/attendance/punch_in/")
        self.assertEqual(resp1_dup.status_code, status.HTTP_400_BAD_REQUEST)

        resp2 = self.client.post("/api/attendance/punch_out/")
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        self.assertIsNotNone(resp2.data["check_out"])

        resp2_dup = self.client.post("/api/attendance/punch_out/")
        self.assertEqual(resp2_dup.status_code, status.HTTP_400_BAD_REQUEST)

    @patch("django.utils.timezone.now")
    def test_punch_in_after_cutoff_flags_late(self, mock_now):
        from datetime import datetime

        mock_now.return_value = datetime(2026, 4, 15, 9, 30, 0)
        self.client.force_authenticate(user=self.emp_user)
        resp = self.client.post("/api/attendance/punch_in/")
        self.assertIn(resp.status_code, [status.HTTP_200_OK, status.HTTP_201_CREATED])
        self.assertEqual(resp.data["status"], "LATE")

    @patch("django.utils.timezone.now")
    def test_punch_in_before_cutoff_flags_present(self, mock_now):
        from datetime import datetime

        mock_now.return_value = datetime(2026, 4, 15, 8, 30, 0)
        self.client.force_authenticate(user=self.emp_user)
        resp = self.client.post("/api/attendance/punch_in/")
        self.assertIn(resp.status_code, [status.HTTP_200_OK, status.HTTP_201_CREATED])
        self.assertEqual(resp.data["status"], "PRESENT")

    def test_check_in_and_check_out_collection_action_aliases(self):
        self.client.force_authenticate(user=self.emp_user)

        resp1 = self.client.post("/api/attendance/check_in/")
        self.assertIn(resp1.status_code, [status.HTTP_200_OK, status.HTTP_201_CREATED])
        self.assertIsNotNone(resp1.data["check_in"])

        resp2 = self.client.post("/api/attendance/check_out/")
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        self.assertIsNotNone(resp2.data["check_out"])


class ManagementCommandTests(APITestCase):
    """Unit tests for verify_deployment and purge_test_data management commands."""

    def setUp(self):
        self.admin = User.objects.create_superuser(
            "admin_test", "admin@test.com", "pass12345"
        )
        self.dept = Department.objects.create(name="QA Testing", description="QA")
        self.emp = _make_employee("EMP-CMD-001", department=self.dept)

    def test_verify_deployment_command_execution(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("verify_deployment", stdout=out)
        output = out.getvalue()
        self.assertIn("Pre-flight Production Deployment Verification", output)
        self.assertIn("Administrative access verified", output)

    def test_purge_test_data_dry_run_preserves_records(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("purge_test_data", dry_run=True, stdout=out)
        self.assertEqual(Employee.objects.count(), 1)
        self.assertIn("[DRY RUN] No records were deleted.", out.getvalue())

    def test_purge_test_data_requires_confirm_or_dry_run(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError

        with self.assertRaises(CommandError):
            call_command("purge_test_data")

    def test_purge_test_data_confirmed_deletion(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("purge_test_data", confirm=True, stdout=out)
        self.assertEqual(Employee.objects.count(), 0)
        self.assertEqual(Department.objects.count(), 1)
        self.assertIn("Successfully purged test records", out.getvalue())

    @override_settings(
        DEBUG=False,
        SECURE_SSL_REDIRECT=True,
        SESSION_COOKIE_SECURE=True,
        CSRF_COOKIE_SECURE=True,
        SECURE_HSTS_SECONDS=31536000,
        SECURE_HSTS_INCLUDE_SUBDOMAINS=True,
        SECURE_HSTS_PRELOAD=True,
        SECURE_CONTENT_TYPE_NOSNIFF=True,
        ALLOWED_HOSTS=["example.com"],
        SECRET_KEY="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!@#$%^&*()_+",
    )
    def test_django_check_deploy_passes_without_issues(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("check", deploy=True, stdout=out, stderr=out)
        self.assertIn("System check identified no issues (0 silenced)", out.getvalue())


class InfrastructureScriptTests(APITestCase):
    """Assertions to verify infrastructure backup, restore, and SSL scripts integrity."""

    def test_backup_script_contains_offsite_sync_hook(self):
        with open("scripts/backup_db.sh", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("BACKUP_OFFSITE_CMD", content)
        self.assertIn("Executing offsite cloud replication hook", content)

    def test_restore_script_contains_preflight_checks(self):
        with open("scripts/restore_db.sh", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("pg_isready", content)
        self.assertIn("USER_CONFIRM", content)

    def test_generate_ssl_script_contains_permission_hardening(self):
        with open("generate-ssl.sh", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("chmod 600", content)
        self.assertIn("chmod 644", content)
        self.assertIn("DOMAIN=", content)


class PayslipPDFAndEmailTests(APITestCase):
    """Unit tests for PDF generation and email delivery of payslips."""

    def setUp(self):
        self.admin = _user_with_role("hr_admin", "ADMIN")
        self.dept = Department.objects.create(name="Finance")
        self.emp = _make_employee(
            "EMP-PAY-01",
            department=self.dept,
            salary=60000,
            email="emp.pay@example.com",
        )
        self.emp_user = _user_with_role("emp_pay", "EMPLOYEE", employee=self.emp)
        self.payslip = Payslip.objects.create(
            employee=self.emp,
            period_year=2026,
            period_month=11,
            basic_salary=5000,
            allowances=500,
            bonus=250,
            tax_deduction=700,
            other_deductions=50,
            currency="USD",
        )

    def test_payslip_pdf_generation_binary(self):
        from employees.services.payslip_pdf import generate_payslip_pdf

        pdf_bytes = generate_payslip_pdf(self.payslip)
        self.assertIsInstance(pdf_bytes, bytes)
        self.assertTrue(pdf_bytes.startswith(b"%PDF"))
        self.assertGreater(len(pdf_bytes), 1000)

    def test_payslip_pdf_endpoint_success(self):
        self.client.force_authenticate(user=self.emp_user)
        resp = self.client.get(f"/api/payslips/{self.payslip.id}/pdf/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertIn("attachment;", resp["Content-Disposition"])

    def test_payslip_send_email_success(self):
        from django.core import mail

        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(f"/api/payslips/{self.payslip.id}/send_email/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["emp.pay@example.com"])
        self.assertEqual(len(mail.outbox[0].attachments), 1)

    def test_payslip_batch_email_success(self):
        self.client.force_authenticate(user=self.admin)
        resp = self.client.post(
            "/api/payslips/batch_email/",
            {"year": 2026, "month": 11},
            format="json",
        )
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(resp.data["sent"], 1)


class CalendarFeedTests(APITestCase):
    """Unit tests for iCalendar feed generation and subscription tokens."""

    def setUp(self):
        self.emp = _make_employee("EMP-CAL-01", email="cal.emp@example.com")
        self.user = _user_with_role("cal_user", "EMPLOYEE", employee=self.emp)
        self.holiday = Holiday.objects.create(name="New Year", date=date(2027, 1, 1))
        self.leave = LeaveRequest.objects.create(
            employee=self.emp,
            leave_type="VL",
            start_date=date(2027, 1, 5),
            end_date=date(2027, 1, 8),
            reason="Vacation trip",
            status="APPROVED",
        )

    def test_calendar_token_endpoint(self):
        self.client.force_authenticate(user=self.user)
        resp = self.client.get("/api/calendar/token/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("calendar_token", resp.data)
        self.assertIn("feed_url", resp.data)
        self.assertIn("webcal_url", resp.data)

    def test_calendar_token_regeneration(self):
        self.client.force_authenticate(user=self.user)
        resp1 = self.client.get("/api/calendar/token/")
        old_token = resp1.data["calendar_token"]

        resp2 = self.client.post("/api/calendar/token/")
        self.assertEqual(resp2.status_code, status.HTTP_200_OK)
        new_token = resp2.data["calendar_token"]
        self.assertNotEqual(old_token, new_token)

    def test_calendar_feed_returns_valid_ics(self):
        token = self.user.profile.get_or_create_calendar_token()
        # Unauthenticated calendar client polling feed
        resp = self.client.get(f"/api/calendar/feed/{token}/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertIn("text/calendar", resp["Content-Type"])
        content = resp.content.decode("utf-8")
        self.assertIn("BEGIN:VCALENDAR", content)
        self.assertIn("Holiday: New Year", content)
        self.assertIn("Leave:", content)
        self.assertIn("END:VCALENDAR", content)

    def test_calendar_feed_with_invalid_token_returns_404(self):
        resp = self.client.get("/api/calendar/feed/non-existent-token/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)


class ExportServiceTests(APITestCase):
    """Unit tests for CSV and Excel dataset exports."""

    def setUp(self):
        self.admin = _user_with_role("export_admin", "ADMIN")
        self.dept = Department.objects.create(name="Technology")
        self.emp = _make_employee("EMP-EXP-01", department=self.dept, salary=90000)
        self.client.force_authenticate(user=self.admin)

    def test_payslips_export_csv_and_xlsx(self):
        Payslip.objects.create(
            employee=self.emp,
            period_year=2026,
            period_month=10,
            basic_salary=7500,
        )
        resp_csv = self.client.get("/api/payslips/export/?format=csv")
        self.assertEqual(resp_csv.status_code, status.HTTP_200_OK)
        self.assertIn("text/csv", resp_csv["Content-Type"])

        resp_xlsx = self.client.get("/api/payslips/export/?format=xlsx")
        self.assertEqual(resp_xlsx.status_code, status.HTTP_200_OK)
        self.assertIn("spreadsheetml", resp_xlsx["Content-Type"])

    def test_attendance_export_csv_and_xlsx(self):
        AttendanceRecord.objects.create(
            employee=self.emp,
            date=date.today(),
            status="PRESENT",
        )
        resp_csv = self.client.get("/api/attendance/export/?format=csv")
        self.assertEqual(resp_csv.status_code, status.HTTP_200_OK)
        self.assertIn("text/csv", resp_csv["Content-Type"])

        resp_xlsx = self.client.get("/api/attendance/export/?format=xlsx")
        self.assertEqual(resp_xlsx.status_code, status.HTTP_200_OK)
        self.assertIn("spreadsheetml", resp_xlsx["Content-Type"])

    def test_leaves_export_csv_and_xlsx(self):
        LeaveRequest.objects.create(
            employee=self.emp,
            leave_type="SL",
            start_date=date.today(),
            end_date=date.today(),
            reason="Sick recovery",
            status="PENDING",
        )
        resp_csv = self.client.get("/api/leaves/export/?format=csv")
        self.assertEqual(resp_csv.status_code, status.HTTP_200_OK)
        self.assertIn("text/csv", resp_csv["Content-Type"])

        resp_xlsx = self.client.get("/api/leaves/export/?format=xlsx")
        self.assertEqual(resp_xlsx.status_code, status.HTTP_200_OK)
        self.assertIn("spreadsheetml", resp_xlsx["Content-Type"])

    def test_departments_headcount_export(self):
        resp_csv = self.client.get("/api/departments/export/?format=csv")
        self.assertEqual(resp_csv.status_code, status.HTTP_200_OK)
        self.assertIn("text/csv", resp_csv["Content-Type"])

        resp_xlsx = self.client.get("/api/departments/export/?format=xlsx")
        self.assertEqual(resp_xlsx.status_code, status.HTTP_200_OK)
        self.assertIn("spreadsheetml", resp_xlsx["Content-Type"])


class ShiftAndRosteringTests(APITestCase):
    """Unit tests for shifts and dynamic schedule rostering."""

    def setUp(self):
        self.dept = Department.objects.create(name="Engineering")
        self.emp = _make_employee(
            "EMP-SHIFT-1",
            department=self.dept,
            salary=80000,
        )
        self.admin = _user_with_role("shift_admin", "ADMIN", employee=self.emp)
        self.shift = Shift.objects.create(
            name="Morning Shift",
            code="MORN-01",
            start_time=time(10, 0),
            end_time=time(18, 0),
            grace_period_minutes=15,
            is_default=False,
        )

    def test_shift_model_late_cutoff(self):
        cutoff = self.shift.get_late_cutoff()
        self.assertEqual(cutoff, time(10, 15))

    def test_shift_assignment_resolution_and_attendance_dynamic_late(self):
        # Assign shift to employee
        ShiftAssignment.objects.create(
            employee=self.emp,
            shift=self.shift,
            start_date=date.today() - timedelta(days=1),
            is_active=True,
        )

        # Punch in at 10:10 (within 10:15 grace period) -> PRESENT
        rec1 = AttendanceRecord.objects.create(
            employee=self.emp,
            date=date.today(),
            check_in=time(10, 10),
        )
        self.assertEqual(rec1.status, "PRESENT")
        self.assertEqual(rec1.shift, self.shift)

        # Punch in at 10:20 (after 10:15 grace period) -> LATE
        rec2 = AttendanceRecord.objects.create(
            employee=self.emp,
            date=date.today() - timedelta(days=1),
            check_in=time(10, 20),
        )
        self.assertEqual(rec2.status, "LATE")

    def test_shift_crud_and_my_shift_api(self):
        self.client.force_authenticate(user=self.admin)
        res = self.client.get("/api/shifts/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        # Check my_shift endpoint
        ShiftAssignment.objects.create(
            employee=self.emp,
            shift=self.shift,
            start_date=date.today(),
            is_active=True,
        )
        resp_my = self.client.get("/api/attendance/my_shift/")
        self.assertEqual(resp_my.status_code, status.HTTP_200_OK)
        self.assertEqual(resp_my.data["shift"]["code"], "MORN-01")


class GeofenceAndIPTests(APITestCase):
    """Unit tests for Geofenced & IP-Restricted Clock-In."""

    def setUp(self):
        self.dept = Department.objects.create(name="Operations")
        self.emp = _make_employee(
            "EMP-GEO-1",
            department=self.dept,
        )
        self.admin = _user_with_role("geo_admin", "ADMIN", employee=self.emp)
        # Office at 37.7749, -122.4194 with 200m radius and allowed subnet 192.168.1.0/24
        self.office = OfficeLocation.objects.create(
            name="HQ Office",
            latitude=37.7749,
            longitude=-122.4194,
            radius_meters=200,
            allowed_ip_ranges="192.168.1.0/24, 10.0.0.5",
            is_active=True,
        )

    def test_haversine_distance(self):
        # Point right next to HQ (<50m away)
        dist = haversine_distance(37.7749, -122.4194, 37.7750, -122.4194)
        self.assertLess(dist, 50.0)

        # Far away point (>1000m)
        dist_far = haversine_distance(37.7749, -122.4194, 37.8000, -122.4194)
        self.assertGreater(dist_far, 1000.0)

    def test_is_ip_allowed(self):
        self.assertTrue(is_ip_allowed("192.168.1.50", "192.168.1.0/24"))
        self.assertTrue(is_ip_allowed("10.0.0.5", "192.168.1.0/24, 10.0.0.5"))
        self.assertFalse(is_ip_allowed("8.8.8.8", "192.168.1.0/24"))

    def test_verify_punch_geofence_in_and_out_of_bounds(self):
        # Inside coordinates
        verified, flagged, reason = verify_punch_geofence(
            37.77491, -122.41941, "1.2.3.4"
        )
        self.assertTrue(verified)
        self.assertFalse(flagged)

        # Outside coordinates and non-whitelisted IP
        verified_out, flagged_out, reason_out = verify_punch_geofence(
            40.7128, -74.0060, "1.2.3.4"
        )
        self.assertFalse(verified_out)
        self.assertTrue(flagged_out)
        self.assertIn("outside", reason_out.lower())

        # Outside coordinates but with whitelisted IP
        verified_ip, flagged_ip, reason_ip = verify_punch_geofence(
            40.7128, -74.0060, "192.168.1.42"
        )
        self.assertTrue(verified_ip)
        self.assertFalse(flagged_ip)

    def test_punch_in_flags_and_manager_resolves_flag(self):
        self.client.force_authenticate(user=self.admin)
        # Punch in from far away coordinates
        res = self.client.post(
            "/api/attendance/punch_in/",
            {"latitude": 51.5074, "longitude": -0.1278},
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        rec = AttendanceRecord.objects.get(employee=self.emp, date=date.today())
        self.assertTrue(rec.is_flagged)
        self.assertIn("outside", rec.flag_reason.lower())

        # Manager resolves flag
        res_resolve = self.client.post(f"/api/attendance/{rec.id}/resolve_flag/")
        self.assertEqual(res_resolve.status_code, status.HTTP_200_OK)
        rec.refresh_from_db()
        self.assertFalse(rec.is_flagged)


class OvertimeWorkflowTests(APITestCase):
    """Unit tests for Overtime & Comp-Off Tracking."""

    def setUp(self):
        self.dept = Department.objects.create(name="Support")
        self.emp = _make_employee(
            "EMP-OT-1",
            department=self.dept,
            salary=72000,
        )
        self.admin = _user_with_role("ot_admin", "ADMIN", employee=self.emp)
        self.client.force_authenticate(user=self.admin)

    def test_overtime_approval_with_comp_off(self):
        self.assertEqual(self.emp.comp_off_days, 0)
        ot = OvertimeRecord.objects.create(
            employee=self.emp,
            date=date.today(),
            hours=8.0,
            rate_multiplier=1.0,
            compensation_type="COMP_OFF",
            status="PENDING",
            reason="Weekend emergency deploy",
        )

        res = self.client.post(f"/api/overtime/{ot.id}/approve/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        ot.refresh_from_db()
        self.assertEqual(ot.status, "APPROVED")
        self.emp.refresh_from_db()
        # 8 hours = 1 comp-off day
        self.assertEqual(self.emp.comp_off_days, 1)

    def test_overtime_approval_with_payout_included_in_payslip(self):
        ot = OvertimeRecord.objects.create(
            employee=self.emp,
            date=date(2026, 3, 15),
            hours=5.0,
            rate_multiplier=1.5,
            compensation_type="PAYOUT",
            status="APPROVED",
            approved_by=self.admin,
            is_processed=False,
            reason="Release crunch",
        )

        # Generate payslip for 2026-03
        res = self.client.post(
            "/api/payslips/generate/",
            {"year": 2026, "month": 3},
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        ot.refresh_from_db()
        self.assertTrue(ot.is_processed)

        slip = Payslip.objects.get(employee=self.emp, period_year=2026, period_month=3)
        self.assertGreater(slip.overtime_pay, 0)
        self.assertGreater(slip.gross_pay, slip.basic_salary)


# ---------------------------------------------------------------------------
# Employee Onboarding & Offboarding Lifecycle Tests
# ---------------------------------------------------------------------------


class LifecycleWorkflowTests(APITestCase):
    def setUp(self):
        self.dept_eng = Department.objects.create(name="Engineering")
        self.dept_sales = Department.objects.create(name="Sales")

        self.admin_emp = _make_employee(
            "EMP-LC-ADM", department=self.dept_eng, position="CTO"
        )
        self.admin = _user_with_role("lc_admin", "ADMIN", employee=self.admin_emp)

        self.hr_emp = _make_employee(
            "EMP-LC-HR", department=self.dept_eng, position="HR Lead"
        )
        self.hr_user = _user_with_role("lc_hr", "HR", employee=self.hr_emp)

        self.mgr_emp = _make_employee(
            "EMP-LC-MGR", department=self.dept_eng, position="Eng Manager"
        )
        self.mgr_user = _user_with_role("lc_mgr", "MANAGER", employee=self.mgr_emp)

        self.emp1 = _make_employee(
            "EMP-LC-1",
            department=self.dept_eng,
            manager=self.mgr_emp,
            position="Software Engineer",
        )
        self.emp1_user = _user_with_role("lc_emp1", "EMPLOYEE", employee=self.emp1)

        self.emp2 = _make_employee(
            "EMP-LC-2",
            department=self.dept_sales,
            position="Account Executive",
        )
        self.emp2_user = _user_with_role("lc_emp2", "EMPLOYEE", employee=self.emp2)

        self.temp_media = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.temp_media, ignore_errors=True)

    def test_auto_onboarding_initiated_on_employee_create(self):
        self.client.force_authenticate(user=self.hr_user)
        payload = {
            "employee_id": "EMP-LC-NEW",
            "first_name": "Abebe",
            "last_name": "Tadesse",
            "email": "abebe.tadesse@example.com",
            "date_of_birth": "1996-03-15",
            "gender": "M",
            "address": "Addis Ababa",
            "department": self.dept_eng.id,
            "position": "Backend Engineer",
            "salary": "75000",
        }
        res = self.client.post("/api/employees/", payload)
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        wf = LifecycleWorkflow.objects.get(
            employee_id=res.data["id"], workflow_type="ONBOARDING"
        )
        self.assertEqual(wf.status, "IN_PROGRESS")
        self.assertGreaterEqual(wf.tasks.count(), 10)
        self.assertTrue(
            EmploymentEvent.objects.filter(
                employee_id=res.data["id"], event_type="ONBOARDING_STARTED"
            ).exists()
        )
        self.assertTrue(
            WorkflowAuditLog.objects.filter(
                workflow=wf, action="WORKFLOW_INITIATED"
            ).exists()
        )

    def test_manual_onboarding_and_duplicate_prevention(self):
        self.client.force_authenticate(user=self.hr_user)
        res = self.client.post(
            "/api/lifecycle-workflows/initiate-onboarding/",
            {"employee": self.emp1.id, "reason": "Manual onboarding"},
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)

        # Duplicate active onboarding must be rejected
        dup = self.client.post(
            "/api/lifecycle-workflows/initiate-onboarding/",
            {"employee": self.emp1.id},
        )
        self.assertEqual(dup.status_code, status.HTTP_400_BAD_REQUEST)

    def test_template_selection_by_department_and_role(self):
        self.client.force_authenticate(user=self.hr_user)
        tpl_res = self.client.post(
            "/api/lifecycle-templates/",
            {
                "name": "Engineering SWE Onboarding",
                "workflow_type": "ONBOARDING",
                "department": self.dept_eng.id,
                "job_role": "Software Engineer",
                "is_active": True,
                "tasks": [
                    {
                        "title": "Setup Dev Workstation",
                        "default_assignee_role": "ADMIN",
                        "priority": "HIGH",
                        "due_days_offset": 1,
                        "is_mandatory": True,
                    },
                    {
                        "title": "Read Engineering Handbook",
                        "default_assignee_role": "EMPLOYEE",
                        "priority": "MEDIUM",
                        "due_days_offset": 3,
                        "is_mandatory": False,
                    },
                ],
            },
            format="json",
        )
        self.assertEqual(tpl_res.status_code, status.HTTP_201_CREATED)

        wf_res = self.client.post(
            "/api/lifecycle-workflows/initiate-onboarding/",
            {"employee": self.emp1.id},
        )
        self.assertEqual(wf_res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(wf_res.data["template_name"], "Engineering SWE Onboarding")
        self.assertEqual(wf_res.data["total_tasks"], 2)

    def test_mandatory_task_validation_and_workflow_completion(self):
        self.client.force_authenticate(user=self.hr_user)
        wf_res = self.client.post(
            "/api/lifecycle-workflows/initiate-onboarding/",
            {"employee": self.emp1.id},
        )
        wf_id = wf_res.data["id"]

        # Completing while mandatory tasks remain pending must fail
        fail_res = self.client.post(f"/api/lifecycle-workflows/{wf_id}/complete/")
        self.assertEqual(fail_res.status_code, status.HTTP_400_BAD_REQUEST)

        # Complete all mandatory tasks and approve any that require approval
        wf = LifecycleWorkflow.objects.get(pk=wf_id)
        for task in wf.tasks.filter(is_mandatory=True):
            res = self.client.post(
                f"/api/lifecycle-tasks/{task.id}/complete/",
                {"completion_notes": "Done"},
            )
            self.assertEqual(res.status_code, status.HTTP_200_OK)
            if task.requires_approval:
                app_res = self.client.post(f"/api/lifecycle-tasks/{task.id}/approve/")
                self.assertEqual(app_res.status_code, status.HTTP_200_OK)

        ok_res = self.client.post(f"/api/lifecycle-workflows/{wf_id}/complete/")
        self.assertEqual(ok_res.status_code, status.HTTP_200_OK)
        self.assertEqual(ok_res.data["status"], "COMPLETED")
        self.assertTrue(
            EmploymentEvent.objects.filter(
                employee=self.emp1, event_type="ONBOARDING_COMPLETED"
            ).exists()
        )

    def test_offboarding_preserves_records_and_admin_deactivation(self):
        # Seed historical attendance/leave/payslip
        LeaveRequest.objects.create(
            employee=self.emp1,
            leave_type="VL",
            start_date=date.today(),
            end_date=date.today(),
            status="PENDING",
        )
        Payslip.objects.create(
            employee=self.emp1,
            period_year=2026,
            period_month=11,
            basic_salary=5000,
        )

        self.client.force_authenticate(user=self.hr_user)
        future_lwd = date.today() + timedelta(days=7)
        res = self.client.post(
            "/api/lifecycle-workflows/initiate-offboarding/",
            {
                "employee": self.emp1.id,
                "reason": "Voluntary resignation",
                "last_working_day": future_lwd.isoformat(),
            },
        )
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        wf_id = res.data["id"]

        # Employee and user remain active on initiation
        self.emp1.refresh_from_db()
        self.emp1_user.refresh_from_db()
        self.assertTrue(self.emp1.is_active)
        self.assertTrue(self.emp1_user.is_active)

        # HR can read offboarding summary (leave + payroll)
        sum_res = self.client.get(
            f"/api/lifecycle-workflows/{wf_id}/offboarding-summary/"
        )
        self.assertEqual(sum_res.status_code, status.HTTP_200_OK)
        self.assertEqual(sum_res.data["pending_leave_requests"], 1)
        self.assertIsNotNone(sum_res.data["latest_payslip"])

        # HR cannot deactivate account (Admin only)
        hr_deact = self.client.post(
            f"/api/lifecycle-workflows/{wf_id}/deactivate-account/"
        )
        self.assertEqual(hr_deact.status_code, status.HTTP_403_FORBIDDEN)

        # Admin cannot deactivate before last_working_day without force
        self.client.force_authenticate(user=self.admin)
        early_deact = self.client.post(
            f"/api/lifecycle-workflows/{wf_id}/deactivate-account/"
        )
        self.assertEqual(early_deact.status_code, status.HTTP_400_BAD_REQUEST)

        # Admin force deactivation succeeds and preserves historical records
        ok_deact = self.client.post(
            f"/api/lifecycle-workflows/{wf_id}/deactivate-account/",
            {"force": True},
        )
        self.assertEqual(ok_deact.status_code, status.HTTP_200_OK)
        self.emp1.refresh_from_db()
        self.emp1_user.refresh_from_db()
        self.assertFalse(self.emp1.is_active)
        self.assertFalse(self.emp1_user.is_active)
        self.assertTrue(Payslip.objects.filter(employee=self.emp1).exists())
        self.assertTrue(LeaveRequest.objects.filter(employee=self.emp1).exists())
        self.assertTrue(
            EmploymentEvent.objects.filter(
                employee=self.emp1, event_type="ACCOUNT_DEACTIVATED"
            ).exists()
        )

    def test_rbac_manager_and_employee_scoping(self):
        self.client.force_authenticate(user=self.hr_user)
        wf1 = self.client.post(
            "/api/lifecycle-workflows/initiate-onboarding/",
            {"employee": self.emp1.id},
        ).data
        wf2 = self.client.post(
            "/api/lifecycle-workflows/initiate-onboarding/",
            {"employee": self.emp2.id},
        ).data

        # Manager sees direct report (emp1) but NOT emp2
        self.client.force_authenticate(user=self.mgr_user)
        mgr_list = self.client.get("/api/lifecycle-workflows/").data
        mgr_ids = {w["id"] for w in mgr_list["results"]}
        self.assertIn(wf1["id"], mgr_ids)
        self.assertNotIn(wf2["id"], mgr_ids)
        self.assertEqual(
            self.client.get(f"/api/lifecycle-workflows/{wf2['id']}/").status_code,
            status.HTTP_404_NOT_FOUND,
        )

        # Employee sees only own workflow and cannot initiate or cancel
        self.client.force_authenticate(user=self.emp1_user)
        emp_list = self.client.get("/api/lifecycle-workflows/").data
        emp_ids = {w["id"] for w in emp_list["results"]}
        self.assertEqual(emp_ids, {wf1["id"]})
        self.assertEqual(
            self.client.post(
                "/api/lifecycle-workflows/initiate-onboarding/",
                {"employee": self.emp2.id},
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.post(
                f"/api/lifecycle-workflows/{wf1['id']}/cancel/"
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

        # Employee cannot update a task assigned to HR
        hr_task = WorkflowTask.objects.filter(
            workflow_id=wf1["id"], assigned_to=self.hr_user
        ).first()
        self.assertIsNotNone(hr_task)
        self.assertEqual(
            self.client.post(
                f"/api/lifecycle-tasks/{hr_task.id}/update-status/",
                {"status": "COMPLETED"},
            ).status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_attachment_upload_security_and_download(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        with override_settings(MEDIA_ROOT=self.temp_media):
            self.client.force_authenticate(user=self.hr_user)
            wf = self.client.post(
                "/api/lifecycle-workflows/initiate-onboarding/",
                {"employee": self.emp1.id},
            ).data
            emp_task = WorkflowTask.objects.filter(
                workflow_id=wf["id"], assigned_to=self.emp1_user
            ).first()

            # Disallowed file extension (.exe)
            self.client.force_authenticate(user=self.emp1_user)
            bad_file = SimpleUploadedFile("malware.exe", b"MZ...")
            bad_res = self.client.post(
                f"/api/lifecycle-tasks/{emp_task.id}/attachments/",
                {"file": bad_file},
                format="multipart",
            )
            self.assertEqual(bad_res.status_code, status.HTTP_400_BAD_REQUEST)

            # Valid PDF upload
            good_file = SimpleUploadedFile(
                "passport.pdf", b"%PDF-1.4 content", content_type="application/pdf"
            )
            good_res = self.client.post(
                f"/api/lifecycle-tasks/{emp_task.id}/attachments/",
                {"file": good_file, "description": "Passport scan"},
                format="multipart",
            )
            self.assertEqual(good_res.status_code, status.HTTP_201_CREATED)
            att_id = good_res.data["id"]

            # Owner can download with nosniff header
            dl_res = self.client.get(f"/api/lifecycle-attachments/{att_id}/download/")
            self.assertEqual(dl_res.status_code, status.HTTP_200_OK)
            self.assertEqual(dl_res["X-Content-Type-Options"], "nosniff")

            # Another employee cannot download
            self.client.force_authenticate(user=self.emp2_user)
            other_dl = self.client.get(
                f"/api/lifecycle-attachments/{att_id}/download/"
            )
            self.assertEqual(other_dl.status_code, status.HTTP_404_NOT_FOUND)

    def test_overdue_detection_and_deduplicated_notifications(self):
        self.client.force_authenticate(user=self.hr_user)
        wf = self.client.post(
            "/api/lifecycle-workflows/initiate-onboarding/",
            {
                "employee": self.emp1.id,
                "start_date": (date.today() - timedelta(days=10)).isoformat(),
            },
        ).data

        # Scan deadlines twice; notifications should be deduplicated
        res1 = self.client.post("/api/lifecycle-workflows/check-deadlines/")
        self.assertEqual(res1.status_code, status.HTTP_200_OK)
        self.assertGreater(res1.data["overdue"], 0)
        count_after_first = Notification.objects.filter(
            verb__startswith="Overdue lifecycle task:"
        ).count()
        self.assertGreater(count_after_first, 0)

        self.client.post("/api/lifecycle-workflows/check-deadlines/")
        count_after_second = Notification.objects.filter(
            verb__startswith="Overdue lifecycle task:"
        ).count()
        self.assertEqual(count_after_first, count_after_second)

        # Stats endpoint reflects overdue tasks
        stats_res = self.client.get("/api/lifecycle-workflows/stats/")
        self.assertEqual(stats_res.status_code, status.HTTP_200_OK)
        self.assertGreater(stats_res.data["overdue_tasks"], 0)

        # Task assignment audit log
        task = WorkflowTask.objects.filter(workflow_id=wf["id"]).first()
        assign_res = self.client.post(
            f"/api/lifecycle-tasks/{task.id}/assign/",
            {"assigned_to": self.mgr_user.id},
        )
        self.assertEqual(assign_res.status_code, status.HTTP_200_OK)
        self.assertTrue(
            WorkflowAuditLog.objects.filter(
                workflow_id=wf["id"], task=task, action="TASK_ASSIGNED"
            ).exists()
        )

    def test_transaction_rollback_on_failure(self):
        from employees.services.lifecycle import initiate_onboarding

        with patch(
            "employees.services.lifecycle._create_tasks_for_workflow",
            side_effect=RuntimeError("Simulated DB failure"),
        ), self.assertRaises(RuntimeError):
            initiate_onboarding(employee=self.emp1, initiated_by=self.hr_user)

        self.assertFalse(
            LifecycleWorkflow.objects.filter(employee=self.emp1).exists()
        )
