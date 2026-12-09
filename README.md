# Employee Management System (EMS) — Full-Stack App (Django + React)

[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-3776AB?style=flat&logo=python&logoColor=white)](https://www.python.org/)
[![Django 5.1](https://img.shields.io/badge/Django-5.1-092E20?style=flat&logo=django&logoColor=white)](https://www.djangoproject.com/)
[![Django REST Framework](https://img.shields.io/badge/DRF-3.15+-A30000?style=flat&logo=django&logoColor=white)](https://www.django-rest-framework.org/)
[![React 18](https://img.shields.io/badge/React-18-61DAFB?style=flat&logo=react&logoColor=black)](https://react.dev/)
[![Vite 5](https://img.shields.io/badge/Vite-5-646CFF?style=flat&logo=vite&logoColor=white)](https://vitejs.dev/)
[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?style=flat&logo=docker&logoColor=white)](https://www.docker.com/)
[![Code Style: Ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

A robust, enterprise-grade full-stack Employee Management System built with **Django REST Framework** (backend) and **React + Vite** (frontend). Features **JWT authentication** with access/refresh token rotation, 4-tier Role-Based Access Control (RBAC), rate limiting, security headers, CORS protection, real-time in-app notifications, document management, holiday calendars, attendance tracking, and automated payroll — all fully containerized with Docker & Nginx.

> 📘 **Looking for comprehensive technical design docs?**  
> Check out the exhaustive [PROJECT_DESCRIPTION.md](PROJECT_DESCRIPTION.md) covering database schema, ER diagrams, token refresh queue mechanics, and deployment architecture.
>
> 🚀 **Preparing for Client Delivery or Production Rollout?**  
> Follow the step-by-step [DEPLOYMENT_CHECKLIST.md](DEPLOYMENT_CHECKLIST.md) covering environment hardening, pre-flight audits, SSL setup, and backup scheduling.

---

## 📑 Table of Contents

- [📖 System Overview](#-system-overview)
- [🛠️ Technology Stack](#️-technology-stack)
- [🔐 Security & Authentication](#-security--authentication)
- [👥 Role-Based Access Control (RBAC)](#-role-based-access-control-rbac)
- [🚀 How to Run the Backend](#-how-to-run-the-backend)
- [🖥️ Running the Frontend (Development Mode)](#️-running-the-frontend-development-mode)
- [🐳 Running with Docker (Recommended)](#-running-with-docker-recommended)
- [📡 API Reference & Endpoints](#-api-reference--endpoints)
- [🌱 Mock Workforce Data](#-mock-workforce-data)
- [✅ Running the Test Suite & Linters](#-running-the-test-suite--linters)
- [📁 Project Directory Structure](#-project-directory-structure)

---

## 📖 System Overview

The **Employee Management System (EMS)** is engineered for HR departments, executive managers, and employees to coordinate organizational workflows through an API-first architecture.

### Key Capabilities

- **Decoupled RESTful Architecture:**
  - Standardized JSON responses across all 11 domain models.
  - CORS-enabled (`django-cors-headers`) for seamless connection with frontend single-page applications.
  - Django REST Framework's interactive Browsable API for in-browser testing and exploration.

- **Enterprise Authentication & Security:**
  - **JWT Authentication** (`djangorestframework-simplejwt`): short-lived access tokens (15 min) + long-lived refresh tokens (7 days) with automatic rotation and blacklisting on logout.
  - **Custom JWT claims**: `role`, `username`, `email`, and `employee_id` embedded in the token payload — eliminates redundant API requests.
  - **Rate limiting**: `django-ratelimit` (5 attempts/min/IP on login) + DRF throttling (100/day anonymous, 2,000/day authenticated).
  - **Security headers**: HSTS, X-Frame-Options (DENY), X-Content-Type-Options, XSS protection, and `CSRF_TRUSTED_ORIGINS` compliance for Django 4/5.
  - **Static & Media Pipelines**: WhiteNoise compressed & manifest static assets with Nginx reverse proxying and persistent `/media/` mounts.
  - **Env-based config**: `python-decouple` — no hardcoded credentials; settings driven from `.env`.

- **Comprehensive HR Modules:**
  - **Departments & Employees:** Full organizational hierarchy with managers, emergency contacts, banking data, soft-deletion, and CSV export.
  - **Attendance & Timekeeping:** Daily clock-in/out, automated late flagging (>09:00 AM), remote status, and monthly work-hour recaps.
  - **Leave Management:** 5 leave categories, day count calculation, supervisor approval/rejection workflows, and annual balances.
  - **Payroll & Payslips:** Automated monthly generation, tax and allowance calculations, net pay derivation, and status tracking.
  - **Performance Reviews:** 5-dimensional competency evaluations (1-5 scale), overall scoring, and employee acknowledgements.
  - **Company Holidays & Documents:** Organization-wide calendar observances and secure multi-part document attachments.
  - **In-App Notifications:** Real-time operational alerts for leave statuses, reviews, and payslips.


## 🛠️ Technology Stack

| Layer | Technology |
|---|---|
| **Backend Framework** | Django 5.x, Django REST Framework 3.15+ |
| **Authentication** | `djangorestframework-simplejwt` (JWT access + refresh tokens) |
| **Rate Limiting** | `django-ratelimit` + DRF throttling |
| **Environment Config** | `python-decouple` |
| **CORS** | `django-cors-headers` |
| **Database** | SQLite (dev) · PostgreSQL-compatible |
| **Frontend** | React 18 + Vite |
| **Web Server** | Nginx (reverse proxy + SSL termination) |
| **App Server** | Gunicorn (multi-worker) |
| **Containerization** | Docker + Docker Compose |
| **Language** | Python 3.11+, JavaScript (ES2022) |

---

## 🔐 Security & Authentication

### JWT Authentication Flow

This project uses **JSON Web Tokens** (via `djangorestframework-simplejwt`) instead of the legacy DRF Token auth.

```
Client              Backend
  │                    │
  │─── POST /api/auth/login/ {username, password} ──→│
  │←── {access, refresh, user} ─────────────────────│
  │                    │
  │   (access token expires in 15 min)
  │                    │
  │─── POST /api/auth/token/refresh/ {refresh} ──────→│
  │←── {access, refresh} ──────────────────────────  │
  │                    │
  │   (refresh token expires in 7 days)
  │   (old refresh is blacklisted — cannot be reused)
  │                    │
  │─── POST /api/auth/logout/ {refresh} ─────────────→│
  │←── {message: "Logged out successfully."} ─────── │
```

### Auth API Endpoints

| Method | Endpoint | Auth Required | Description |
|--------|----------|--------------|-------------|
| `POST` | `/api/auth/login/` | ❌ | Exchange credentials for JWT pair |
| `POST` | `/api/auth/token/refresh/` | ❌ | Rotate refresh → new access token |
| `POST` | `/api/auth/token/verify/` | ❌ | Validate any token |
| `POST` | `/api/auth/logout/` | ✅ Bearer | Blacklist refresh token |
| `GET` | `/api/auth/user/` | ✅ Bearer | Current user info |
| `GET` | `/api/auth/me/` | ✅ Bearer | Full employee self-service profile |

### Environment Configuration

Copy `.env.example` to `.env` and fill in your values:

```bash
cp .env.example .env
```

Key variables:

| Variable | Default | Description |
|----------|---------|-------------|
| `SECRET_KEY` | — | Django secret key (generate with `python -c "import secrets; print(secrets.token_urlsafe(50))"`) |
| `DEBUG` | `False` | Enable Django debug mode |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1` | Comma-separated allowed hosts |
| `JWT_ACCESS_TOKEN_LIFETIME_MINUTES` | `15` | Access token lifetime in minutes |
| `JWT_REFRESH_TOKEN_LIFETIME_DAYS` | `7` | Refresh token lifetime in days |
| `CORS_ALLOWED_ORIGINS` | — | Comma-separated allowed frontend origins (prod) |
| `SECURE_SSL_REDIRECT` | `False` | Redirect HTTP → HTTPS in production |

### Rate Limiting

- **Login endpoint**: max **5 attempts per minute per IP** (`django-ratelimit`). Returns `429 Too Many Requests` when exceeded.
- **All anonymous endpoints**: **100 requests/day** (DRF throttling).
- **Authenticated endpoints**: **2000 requests/day** per user.

---

## 👥 Role-Based Access Control (RBAC)

The application enforces four hierarchical authorization roles managed in `employees/permissions.py`:

| Role | Scope & Privileges |
|---|---|
| 👑 **ADMIN** | Full system governance. Can create, edit, and delete any resource, including permanent hard deletion (`?hard=true`) and department deletion. |
| 🧑‍💼 **HR** | Workforce lifecycle administration. Can register employees, update contracts, manage departments, generate bulk payroll, upload documents, and approve leave requests. |
| 👔 **MANAGER** | Team leadership. Can view department members, submit performance evaluations, conduct reviews, and approve/reject leave requests for direct reports. |
| 👤 **EMPLOYEE** | Self-service portal. Can view their own profile, submit leave requests, punch daily clock-in/clock-out, view their own payslips, and acknowledge performance reviews. |

---

## 🚀 How to Run the Backend

Follow these step-by-step instructions to set up and run the Django DRF backend server locally.

### Prerequisites

- [Python 3.10+](https://www.python.org/downloads/)
- `pip` package manager
- Virtual environment tool (`venv`)

---

### Step 1: Navigate to the Project Directory

```bash
cd /path/to/PRODIGY_FS_02
```

---

### Step 2: Create and Activate a Virtual Environment

- **Linux / macOS:**
  ```bash
  python3 -m venv venv
  source venv/bin/activate
  ```

- **Windows (Command Prompt):**
  ```cmd
  python -m venv venv
  venv\Scripts\activate
  ```

- **Windows (PowerShell):**
  ```powershell
  python -m venv venv
  .\venv\Scripts\Activate.ps1
  ```

---

### Step 3: Install Required Dependencies

```bash
pip install -r requirements.txt
```

---

### Step 4: Apply Database Migrations

Create and run database migrations to prepare the database schema and authentication tables:

```bash
python manage.py makemigrations employees
python manage.py migrate
```

---

### Step 5: Create an Admin / Superuser Account

Create an administrative user to log in and obtain an authentication token:

```bash
python manage.py createsuperuser
```
Provide a **username**, **email**, and **password** when prompted.

---

### Step 6: Start the Development Server

Make sure your virtual environment is active (your prompt should show `(venv)`):

```bash
python manage.py runserver
```

> **Note:** If `python` gives `command not found` (e.g. with `pyenv`), either activate your virtual environment (`source venv/bin/activate`), set your pyenv version (`pyenv local 3.11.9`), or run with `python3 manage.py runserver`.

The API will be accessible at: **`http://127.0.0.1:8000/api/`**

---

### ⚠️ Troubleshooting Common Setup Errors

- **`pyenv: python: command not found`**
  - **Reason:** Pyenv is managing your Python versions, but no local/global version is active, or the virtual environment has not been activated.
  - **Fix 1 (Activate Virtual Environment):**
    ```bash
    source venv/bin/activate
    ```
    *(Once activated, `python` will point directly to your virtual environment's Python interpreter).*
  - **Fix 2 (Set Pyenv Version):**
    ```bash
    pyenv local 3.11.9
    ```
  - **Fix 3 (Direct python3 invocation):**
    ```bash
    python3 manage.py runserver
    ```

---

## 🖥️ Running the Frontend (Development Mode)

The React frontend is a **Vite** app. For active development, run the Django backend and the Vite dev server side-by-side with hot reload.

### Prerequisites
- [Node.js](https://nodejs.org/) (v20+)
- `npm`

### Step 1: Start the Backend First

With your virtual environment active and migrations applied (see backend steps above), run in one terminal:

```bash
python manage.py runserver
```

The API will be available at `http://127.0.0.1:8000/api/`.

### Step 2: Install Frontend Dependencies

In a **second terminal**:

```bash
cd frontend
npm install
```

### Step 3: Start the Vite Dev Server

```bash
npm run dev
```

The app will open at **[https://localhost:5173](https://localhost:5173)** (Vite will serve HTTPS because dev certificates exist in `frontend/ssl/`; visit `http://localhost:5173` if your browser blocks the self-signed cert).

> **Note — API base URL:** The frontend reads `VITE_API_URL` from `frontend/.env` (see `src/api/client.js`) and falls back to `http://127.0.0.1:8000/api/`. In dev mode you normally don't need to set anything — just make sure the Django server is running. If your API runs elsewhere, create `frontend/.env`:
>
> ```env
> VITE_API_URL=http://127.0.0.1:8000/api/
> ```

### Step 4: Log In

Open the app in your browser and sign in with the superuser credentials created in **Step 5** of the backend setup (or see the Mock Data section below to seed demo employees first).

### Useful Frontend Commands

```bash
cd frontend
npm run dev      # start Vite dev server with hot reload
npm run build    # production build (outputs to dist/)
npm run preview  # preview the production build locally
npm run lint     # lint with oxlint
```

### 🔍 Verifying Both Apps Are Running

| Check | How | Expected |
|---|---|---|
| Backend API | Open `http://127.0.0.1:8000/api/` | DRF Browsable API page (JSON/HTML) |
| Backend admin | Open `http://127.0.0.1:8000/admin/` | Django admin login page |
| Frontend | Open the Vite URL (`https://localhost:5173`) | React login page renders |
| End-to-end | Log in via the React app | Redirects to Dashboard with live stats |

You can also smoke-test the API from the terminal:

```bash
# 1. Login request (returns JWT access & refresh token pair)
curl -X POST http://127.0.0.1:8000/api/auth/login/ \
  -H "Content-Type: application/json" \
  -d '{"username": "<your_username>", "password": "<your_password>"}'

# 2. List employees using the Bearer token from the login response
curl http://127.0.0.1:8000/api/employees/ \
  -H "Authorization: Bearer <your_access_token_here>"
```

---

## ✅ Running the Test Suite & Linters

The codebase includes test coverage and fast static analysis tooling for both backend and frontend.

### 1. Run Backend Tests
With your virtual environment active:

```bash
python manage.py test employees -v 2
```

### 2. Lint and Format Python Code (Ruff)
Check and format Python code following PEP8 standards:

```bash
# Check for lint errors
ruff check .

# Automatically apply formatting
ruff format .
```

### 3. Lint the Frontend (Oxlint)
```bash
cd frontend
npm run lint
```

### 4. Verify Production Build Compiles
```bash
cd frontend
npm run build
```

---

## 🐳 Running with Docker (Recommended)

The full-stack Employee Management System is fully containerized using **Docker** and **Docker Compose**, providing a production-ready, zero-configuration setup for both the backend and frontend.

### Container Architecture

- **`ems_backend` (Django DRF):** Runs on Python 3.11-slim, auto-applies migrations on startup, persists data via SQLite volume mount, and exposes port `8000`.
- **`ems_frontend` (React + Nginx):** Uses a multi-stage Docker build (`node:20-alpine` -> `nginx:alpine`). Nginx serves optimized production static assets, terminates SSL/TLS, and reverse-proxies `/api/` and `/admin/` requests to the backend container.

### Step-by-Step Instructions

#### 1. Generate SSL Certificates (Optional for HTTPS)
```bash
chmod +x generate-ssl.sh
./generate-ssl.sh
```

#### 2. Build and Start All Services

From the project root directory, run:

```bash
docker-compose up --build
```

> **Tip:** Add the `-d` flag to run in detached (background) mode:
> ```bash
> docker-compose up --build -d
> ```

#### 2. Access the Application

Once the build finishes and containers start:
- 🌐 **React Frontend Application:** [http://localhost:5173](http://localhost:5173) or [http://localhost](http://localhost)
- 📡 **Django REST API Root:** [http://localhost:8000/api/](http://localhost:8000/api/)
- ⚙️ **Django Administration Panel:** [http://localhost:8000/admin/](http://localhost:8000/admin/)

---

### Useful Docker Commands

#### Create an Administrative User in Docker

Create a superuser directly inside the running backend container to log in via the React frontend or Django admin:

```bash
docker-compose exec backend python manage.py createsuperuser
```

#### View Live Container Logs

```bash
# View logs from all services
docker-compose logs -f

# View logs from only the backend
docker-compose logs -f backend

# View logs from only the frontend
docker-compose logs -f frontend
```

#### Run Database Migrations Manually

```bash
docker-compose exec backend python manage.py migrate
```

#### Stop All Services

```bash
docker-compose down
```

#### Rebuild Services After Code Changes

```bash
docker-compose up --build
```

---

## 📡 API Reference & Endpoints

Base URL: `http://127.0.0.1:8000/api/`

### 1. Authentication Endpoints

| Method | Endpoint | Description | Auth Required |
|---|---|---|---|
| `POST` | `/api/auth/login/` | Authenticate with `username` & `password`. Returns JWT `access` & `refresh` tokens + user profile. | No |
| `POST` | `/api/auth/token/refresh/` | Rotate expired access token using refresh token. | No |
| `POST` | `/api/auth/token/verify/` | Validate token validity & expiration. | No |
| `POST` | `/api/auth/logout/` | Blacklist refresh token and invalidate session. | Yes (Bearer) |
| `GET` | `/api/auth/me/` | Self-service full employee profile of currently authenticated user. | Yes (Bearer) |
| `GET` | `/api/auth/user/` | Retrieve basic user identity and RBAC role. | Yes (Bearer) |

#### Authentication Header
Include the JWT access token in HTTP request headers for all protected endpoints:
```http
Authorization: Bearer <your_access_token_here>
```

---

### 2. Department Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/departments/` | List all departments (includes active employee count). |
| `POST` | `/api/departments/` | Create a new department (`name`, `description`). |
| `GET` | `/api/departments/{id}/` | Retrieve department details. |
| `PUT` / `PATCH` | `/api/departments/{id}/` | Update department details. |
| `DELETE` | `/api/departments/{id}/` | Delete a department. |

---

### 3. Employee Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/employees/` | List employees (paginated, supports search and filtering). |
| `POST` | `/api/employees/` | Create a new employee record. |
| `GET` | `/api/employees/{id}/` | Retrieve employee full profile (includes computed age, service years, and effective experience). |
| `PUT` / `PATCH` | `/api/employees/{id}/` | Update employee information. |
| `DELETE` | `/api/employees/{id}/` | Soft delete employee (`is_active=False`). Use `?hard=true` for permanent delete. |
| `POST` | `/api/employees/{id}/restore/` | Restore a deactivated employee. |
| `GET` | `/api/employees/stats/` | Retrieve aggregate workforce metrics for dashboard display. |
| `GET` | `/api/employees/export/` | Download the filtered employee directory as CSV. |

#### Query Parameters for `/api/employees/`
- `?search=<term>`: Search across `first_name`, `last_name`, `employee_id`, `email`, and `position`.
- `?department=<id>`: Filter by department ID.
- `?employment_status=<FT|PT|CT|IN>`: Filter by employment status.
- `?min_salary=<n>` / `?max_salary=<n>`: Filter by annual salary range.
- `?min_experience=<years>`: Only employees whose total experience (prior + service) meets the threshold.
- `?is_active=<true|false>`: Filter by active/inactive state (default: `true`).
- `?all=true`: Return all records regardless of active status.
- `?ordering=<field>`: Order results (e.g. `ordering=-created_at`, `ordering=salary`, `ordering=salary_monthly`).
- `?page=<number>`: Page navigation.

---

### 4. Leave Request Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/leaves/` | List leave requests (filter by `employee`, `status`, `leave_type`). |
| `POST` | `/api/leaves/` | Submit a new leave request. |
| `GET` / `PUT` / `PATCH` / `DELETE` | `/api/leaves/{id}/` | Standard leave record operations. |
| `POST` | `/api/leaves/{id}/approve/` | Approve a pending request (records reviewer). |
| `POST` | `/api/leaves/{id}/reject/` | Reject a pending request. |
| `POST` | `/api/leaves/{id}/cancel/` | Cancel an approved request. |

Leave types: `VL` (Vacation), `SL` (Sick), `PL` (Personal), `ML` (Maternity/Paternity), `UL` (Unpaid).

---

### 5. Attendance Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/attendance/` | List attendance records (filter by `employee`, `date`, `date_after`, `date_before`, `status`). |
| `POST` | `/api/attendance/` | Create a daily attendance record (one per employee/day). |
| `POST` | `/api/attendance/{id}/check_in/` | Record the check-in time. |
| `POST` | `/api/attendance/{id}/check_out/` | Record the check-out time. |
| `GET` | `/api/attendance/summary/?year=&month=` | Per-employee attendance counts for a month. |

Statuses: `PRESENT`, `LATE` (auto-flagged after 09:00 check-in), `ABSENT`, `LEAVE`, `REMOTE`.

---

### 6. Payroll (Payslip) Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/payslips/` | List payslips (filter by `employee`, `department`, `year`, `month`). |
| `POST` | `/api/payslips/` | Create a single payslip (`net_pay` is derived server-side). |
| `PUT` / `PATCH` / `DELETE` | `/api/payslips/{id}/` | Standard payslip operations. |
| `POST` | `/api/payslips/generate/` | Bulk-generate payslips for all active employees for a period (`year`, `month`). |
| `GET` | `/api/payslips/summary/?year=&month=` | Aggregate gross/net/tax totals for payroll dashboards. |

---

### 7. Performance Review Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/performance-reviews/` | List reviews (filter by `employee`, `department`, `status`, `review_period`). |
| `POST` | `/api/performance-reviews/` | Create a draft review with 1–5 competency scores. |
| `PUT` / `PATCH` / `DELETE` | `/api/performance-reviews/{id}/` | Standard review operations. |
| `POST` | `/api/performance-reviews/{id}/complete/` | Mark a draft as completed (records the reviewer). |
| `POST` | `/api/performance-reviews/{id}/acknowledge/` | Employee acknowledges a completed review. |
| `GET` | `/api/performance-reviews/summary/` | Rating distribution, top performers, and department averages. |

---

### 8. Holiday Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/holidays/` | List company observed holidays. |
| `POST` | `/api/holidays/` | Add a new holiday date (HR/Admin only). |
| `GET` / `PUT` / `PATCH` / `DELETE` | `/api/holidays/{id}/` | Manage holiday details. |

---

### 9. Employee Document Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/documents/` | List documents (own for employees; all for HR/Admin). |
| `POST` | `/api/documents/` | Upload document file with metadata (multipart/form-data). |
| `GET` / `DELETE` | `/api/documents/{id}/` | Download or delete an employee document. |

---

### 10. Employment Event Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/employment-events/` | List milestone timeline events (promotions, status changes). |
| `POST` | `/api/employment-events/` | Record new employment event (HR/Admin). |
| `GET` / `PUT` / `DELETE` | `/api/employment-events/{id}/` | Manage milestone event entry. |

---

### 11. Notification Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/notifications/` | List current user's in-app notifications. |
| `PATCH` | `/api/notifications/{id}/` | Mark individual notification as read. |
| `POST` | `/api/notifications/mark_all_read/` | Mark all notifications as read for current user. |
| `GET` | `/api/notifications/unread_count/` | Get count of pending unread alerts. |

---

### 12. Employee Lifecycle (Onboarding & Offboarding) Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/lifecycle-workflows/` | List RBAC-scoped onboarding/offboarding workflows (supports `search`, `workflow_type`, `status`, `department`, `employee`). |
| `POST` | `/api/lifecycle-workflows/initiate-onboarding/` | Initiate an onboarding workflow (HR/Admin). Also auto-initiated on `HIRED` `EmploymentEvent`. |
| `POST` | `/api/lifecycle-workflows/initiate-offboarding/` | Initiate an offboarding workflow with `reason` & `last_working_day` (HR/Admin). |
| `GET` | `/api/lifecycle-workflows/{id}/` | Retrieve workflow details, tasks, and immutable audit logs. |
| `POST` | `/api/lifecycle-workflows/{id}/complete/` | Approve and complete workflow (blocks if mandatory tasks are incomplete/unapproved). |
| `POST` | `/api/lifecycle-workflows/{id}/cancel/` | Cancel an active workflow with audit trail (HR/Admin). |
| `POST` | `/api/lifecycle-workflows/{id}/deactivate-account/` | Authorized Admin-only account deactivation preserving historical records. |
| `GET` | `/api/lifecycle-workflows/{id}/offboarding-summary/` | HR/Admin read-only summary of remaining leave, attendance flags, and latest payslip. |
| `GET` | `/api/lifecycle-workflows/{id}/audit-logs/` | Immutable workflow and task audit history. |
| `GET` | `/api/lifecycle-workflows/stats/` | Dashboard metrics (active onboarding/offboarding, overdue tasks, pending approvals). |
| `POST` | `/api/lifecycle-workflows/check-deadlines/` | Scan active tasks for approaching/overdue deadlines and send deduplicated alerts (HR/Admin). |
| `GET` / `POST` | `/api/lifecycle-tasks/` | List RBAC-scoped tasks (`my_tasks=true`, `overdue=true`) or add tasks (HR/Admin). |
| `POST` | `/api/lifecycle-tasks/{id}/update-status/` | Update task status (`PENDING`, `IN_PROGRESS`, `COMPLETED`, `BLOCKED`) and comments. |
| `POST` | `/api/lifecycle-tasks/{id}/complete/` | Mark task completed with completion notes. |
| `POST` | `/api/lifecycle-tasks/{id}/assign/` | Assign or reassign a task (HR/Admin or direct manager). |
| `POST` | `/api/lifecycle-tasks/{id}/approve/` | Approve a completed task requiring approval (HR/Admin/Manager). |
| `POST` | `/api/lifecycle-tasks/{id}/attachments/` | Upload supporting document (`.pdf`, `.png`, `.jpg`, `.jpeg`, `.doc`, `.docx`, `.xls`, `.xlsx`, max 10 MB). |
| `GET` | `/api/lifecycle-attachments/{id}/download/` | Securely stream attachment with `X-Content-Type-Options: nosniff`. |
| `GET` / `POST` / `PATCH` / `DELETE` | `/api/lifecycle-templates/` | Manage reusable department/role-scoped onboarding & offboarding templates (HR/Admin). |

#### Lifecycle Workflow Architecture & RBAC
- **Models**: `WorkflowTemplate`, `WorkflowTemplateTask`, `LifecycleWorkflow` (with partial `UniqueConstraint` preventing duplicate active workflows per employee & type), `WorkflowTask`, `WorkflowAttachment`, `WorkflowAuditLog` (immutable), plus `EmploymentEvent` milestones (`ONBOARDING_STARTED`, `ONBOARDING_COMPLETED`, `OFFBOARDING_STARTED`, `OFFBOARDING_COMPLETED`, `ACCOUNT_DEACTIVATED`).
- **RBAC**:
  - **ADMIN**: Full workflow & template management, approvals, and authorized account deactivation.
  - **HR**: Initiate/manage onboarding & offboarding, assign/approve tasks, review offboarding leave/payroll summaries.
  - **MANAGER**: View direct reports' workflows, complete/approve assigned handover tasks, reassign team tasks.
  - **EMPLOYEE**: Self-service view of own workflow & assigned tasks, update status, add comments, upload documents.
- **Migrations & Testing**: Run `python manage.py migrate` to apply `0012_...`, and `python manage.py test employees.tests.LifecycleWorkflowTests` (or `python manage.py test` for the full suite).

---

## 🌱 Mock Data

Populate the database with a realistic mock workforce for development and demos:

```bash
python manage.py seed_employees            # 60 employees if DB is empty
python manage.py seed_employees --force    # wipe and reseed
python manage.py seed_employees --count 100 --force
```

The seeder creates 7 departments plus employees with randomized names, positions, salaries, prior experience, emergency contacts, and hire dates; ~15 leave requests across the approval workflow; 30 days of attendance records (weekdays only, with late/absent/remote distributions); three months of payslips with variable allowances, bonuses, and deductions; and performance reviews across two review periods.

---

## 📁 Project Structure

```text
PRODIGY_FS_02/
├── Dockerfile                  # Django backend Docker container configuration
├── .dockerignore               # Backend Docker build exclusion rules
├── docker-compose.yml          # Orchestrates backend & frontend containers
├── generate-ssl.sh             # Local dev SSL certificate generator script
├── manage.py                   # Django management script
├── requirements.txt            # Python dependencies (Django, DRF, SimpleJWT, CORS)
├── ruff.toml                   # Python code formatter and linter configuration
├── db.sqlite3                  # SQLite database (persisted via Docker volume)
├── README.md                   # Main project overview & quickstart guide
├── PROJECT_DESCRIPTION.md      # Deep-dive architecture, ER diagrams & system spec
├── employee_system/            # Django root project configuration
│   ├── settings.py             # DRF, CORS, SimpleJWT, Throttling & Database config
│   ├── urls.py                 # Root URL routing (/api/ & /admin/)
│   ├── asgi.py                 # ASGI application entrypoint
│   └── wsgi.py                 # WSGI application entrypoint
├── employees/                  # Employee management API application
│   ├── models.py               # 11 Domain models (Employee, Department, Leave, Attendance, etc.)
│   ├── serializers.py          # DRF serializers with validation rules
│   ├── urls.py                 # DRF DefaultRouter and JWT auth routes
│   ├── views.py                # ModelViewSets and specialized APIViews
│   ├── permissions.py          # RBAC permission classes & role predicate helpers
│   ├── notifications.py        # Centralized notification dispatch helper
│   ├── admin.py                # Django admin panel registrations
│   ├── tests.py                # Comprehensive API and model test suite
│   └── management/commands/    # Custom CLI commands (seed_employees mock data)
└── frontend/                   # React Single Page Application (Vite bundler)
    ├── Dockerfile              # Multi-stage production build (Node 20 -> Nginx Alpine)
    ├── nginx.conf              # Nginx reverse proxy, SSL termination & SPA router config
    ├── .dockerignore           # Frontend Docker build exclusions
    ├── package.json            # React 18, Vite, Axios, React Router, Lucide React
    └── src/
        ├── api/                # Axios client with JWT refresh interceptor queue
        ├── context/            # AuthContext (token state & RBAC predicates)
        ├── components/         # ProtectedRoute, Layout, Navbar, Sidebar, modals
        └── pages/              # Login, Dashboard, Employees, Departments, Leave, Attendance, Payroll, Performance
```

---

## ✨ Recent Frontend & System Enhancements

| Enhancement | Description | Scope |
|---|---|---|
| **Runtime Crash Fix** | Resolved missing `Check` icon import in `Performance.jsx`, preventing `ReferenceError` crashes. | `frontend/src/pages/Performance.jsx` |
| **Notifications Dropdown** | Added real-time notification bell in navbar with unread count badge, dropdown tray, and mark-as-read actions. | `frontend/src/components/Layout.jsx` |
| **Upcoming Holidays Widget** | Integrated company holiday calendar widget into Dashboard with direct leave calendar links. | `frontend/src/pages/Dashboard.jsx` |
| **Payroll CSV Export** | Wired filtered payslip CSV export button to download instant payroll reports. | `frontend/src/pages/Payroll.jsx` |
| **Department Search Filter** | Added real-time department name and description search filtering. | `frontend/src/pages/Departments.jsx` |
| **Career Timeline & Documents** | Expanded Employee Profile modal with interactive Career Timeline events and multipart document management. | `frontend/src/components/EmployeeDetailModal.jsx` |
| **Attendance Rollup & Presets** | Added executive attendance summary cards and date-range quick filters (Today, This Week, This Month). | `frontend/src/pages/Attendance.jsx` |
| **Modal Accessibility** | Implemented Escape key dismissing and ARIA dialog semantics across all application modals. | All Modal Components |
| **Model Synchronization** | Fixed automatic `salary_monthly` recomputation on annual salary update and flexible `hire_date` setting. | `employees/models.py` |

---

## 📄 License & Attribution

This project is licensed under the **MIT License**. Created as part of the Prodigy InfoTech Full-Stack Software Engineering program. See [PROJECT_DESCRIPTION.md](PROJECT_DESCRIPTION.md) for full architectural documentation.

