import { useState, useEffect, useCallback } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import {
  GitPullRequest,
  UserPlus,
  UserMinus,
  CheckCircle2,
  Clock,
  AlertTriangle,
  FileText,
  Upload,
  Download,
  Plus,
  Trash2,
  ArrowLeft,
  Search,
  ShieldAlert,
  Loader2,
  X,
  ClipboardList,
  Layers,
  CheckSquare,
  History,
} from 'lucide-react';
import {
  lifecycleApi,
  workflowTaskApi,
  workflowTemplateApi,
  workflowAttachmentApi,
  employeeApi,
  departmentApi,
} from '../api';
import { useAuth } from '../context/useAuth';
import './Lifecycle.css';

const STATUS_LABELS = {
  NOT_STARTED: 'Not Started',
  IN_PROGRESS: 'In Progress',
  PENDING_APPROVAL: 'Pending Approval',
  COMPLETED: 'Completed',
  CANCELLED: 'Cancelled',
};

const TASK_STATUS_LABELS = {
  PENDING: 'Pending',
  IN_PROGRESS: 'In Progress',
  COMPLETED: 'Completed',
  BLOCKED: 'Blocked',
};

export default function Lifecycle() {
  const { id: routeWorkflowId } = useParams();
  const navigate = useNavigate();
  const { isAdmin, isHR, isManager, role } = useAuth();

  const [tab, setTab] = useState(routeWorkflowId ? 'detail' : isHR || isManager ? 'dashboard' : 'my-tasks');
  const [selectedWorkflow, setSelectedWorkflow] = useState(null);
  const [offboardingSummary, setOffboardingSummary] = useState(null);

  const [stats, setStats] = useState(null);
  const [workflows, setWorkflows] = useState([]);
  const [myTasks, setMyTasks] = useState([]);
  const [templates, setTemplates] = useState([]);
  const [employees, setEmployees] = useState([]);
  const [departments, setDepartments] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [toast, setToast] = useState(null);

  // Filters
  const [search, setSearch] = useState('');
  const [filterType, setFilterType] = useState('');
  const [filterStatus, setFilterStatus] = useState('');
  const [filterDept, setFilterDept] = useState('');

  // Modals
  const [showOnboardModal, setShowOnboardModal] = useState(false);
  const [onboardForm, setOnboardForm] = useState({
    employee: '',
    template: '',
    start_date: new Date().toISOString().split('T')[0],
    target_completion_date: '',
    reason: 'New hire onboarding',
    notes: '',
  });

  const [showOffboardModal, setShowOffboardModal] = useState(false);
  const [offboardForm, setOffboardForm] = useState({
    employee: '',
    template: '',
    reason: '',
    last_working_day: new Date().toISOString().split('T')[0],
    notes: '',
  });

  const [showTemplateModal, setShowTemplateModal] = useState(false);
  const [editingTemplate, setEditingTemplate] = useState(null);
  const [templateForm, setTemplateForm] = useState({
    name: '',
    workflow_type: 'ONBOARDING',
    department: '',
    job_role: '',
    description: '',
    is_active: true,
    is_default: false,
    tasks: [
      {
        title: '',
        description: '',
        default_assignee_role: 'HR',
        priority: 'MEDIUM',
        due_days_offset: 7,
        is_mandatory: true,
        requires_approval: false,
      },
    ],
  });

  const [showTaskModal, setShowTaskModal] = useState(false);
  const [newTaskForm, setNewTaskForm] = useState({
    title: '',
    description: '',
    priority: 'MEDIUM',
    due_date: '',
    is_mandatory: true,
    requires_approval: false,
  });

  const [taskNotesDraft, setTaskNotesDraft] = useState({});
  const [submitting, setSubmitting] = useState(false);

  const showToast = (message, type = 'success') => {
    setToast({ message, type });
    setTimeout(() => setToast(null), 4000);
  };

  const loadCoreData = useCallback(async () => {
    try {
      setLoading(true);
      setError('');
      const params = {};
      if (search) params.search = search;
      if (filterType) params.workflow_type = filterType;
      if (filterStatus) params.status = filterStatus;
      if (filterDept) params.department = filterDept;

      const [statsData, wfData, myTasksData, tplData, empData, deptData] =
        await Promise.all([
          lifecycleApi.getStats(),
          lifecycleApi.getAll(params),
          workflowTaskApi.getAll({ my_tasks: 'true' }),
          workflowTemplateApi.getAll(),
          isHR || isManager ? employeeApi.getAll({ all: 'true' }) : Promise.resolve([]),
          departmentApi.getAll(),
        ]);

      setStats(statsData);
      setWorkflows(wfData.results || (Array.isArray(wfData) ? wfData : []));
      setMyTasks(myTasksData.results || (Array.isArray(myTasksData) ? myTasksData : []));
      setTemplates(tplData.results || (Array.isArray(tplData) ? tplData : []));
      setEmployees(empData.results || (Array.isArray(empData) ? empData : []));
      setDepartments(deptData.results || (Array.isArray(deptData) ? deptData : []));
    } catch (err) {
      console.error('Failed to load lifecycle data:', err);
      setError('Failed to load employee lifecycle data.');
    } finally {
      setLoading(false);
    }
  }, [search, filterType, filterStatus, filterDept, isHR, isManager]);

  const loadWorkflowDetail = useCallback(
    async (wfId) => {
      try {
        setLoading(true);
        const detail = await lifecycleApi.getById(wfId);
        setSelectedWorkflow(detail);
        setTab('detail');
        if (isHR && detail.workflow_type === 'OFFBOARDING') {
          try {
            const summary = await lifecycleApi.getOffboardingSummary(wfId);
            setOffboardingSummary(summary);
          } catch {
            setOffboardingSummary(null);
          }
        } else {
          setOffboardingSummary(null);
        }
      } catch (err) {
        console.error('Failed to load workflow detail:', err);
        showToast('Could not load workflow details.', 'error');
      } finally {
        setLoading(false);
      }
    },
    [isHR]
  );

  useEffect(() => {
    loadCoreData();
  }, [loadCoreData]);

  useEffect(() => {
    if (routeWorkflowId) {
      loadWorkflowDetail(routeWorkflowId);
    }
  }, [routeWorkflowId, loadWorkflowDetail]);

  const openWorkflowDetail = (wfId) => {
    navigate(`/lifecycle/${wfId}`);
  };

  const handleInitiateOnboarding = async (e) => {
    e.preventDefault();
    try {
      setSubmitting(true);
      const payload = {
        employee: parseInt(onboardForm.employee, 10),
        template: onboardForm.template ? parseInt(onboardForm.template, 10) : null,
        start_date: onboardForm.start_date || null,
        target_completion_date: onboardForm.target_completion_date || null,
        reason: onboardForm.reason,
        notes: onboardForm.notes,
      };
      const created = await lifecycleApi.initiateOnboarding(payload);
      showToast(`Onboarding initiated for ${created.employee_name}.`);
      setShowOnboardModal(false);
      await loadCoreData();
      openWorkflowDetail(created.id);
    } catch (err) {
      const msg = err.response?.data?.detail || 'Failed to initiate onboarding.';
      showToast(Array.isArray(msg) ? msg.join(' ') : msg, 'error');
    } finally {
      setSubmitting(false);
    }
  };

  const handleInitiateOffboarding = async (e) => {
    e.preventDefault();
    try {
      setSubmitting(true);
      const payload = {
        employee: parseInt(offboardForm.employee, 10),
        template: offboardForm.template ? parseInt(offboardForm.template, 10) : null,
        reason: offboardForm.reason,
        last_working_day: offboardForm.last_working_day,
        notes: offboardForm.notes,
      };
      const created = await lifecycleApi.initiateOffboarding(payload);
      showToast(`Offboarding initiated for ${created.employee_name}.`);
      setShowOffboardModal(false);
      await loadCoreData();
      openWorkflowDetail(created.id);
    } catch (err) {
      const msg = err.response?.data?.detail || 'Failed to initiate offboarding.';
      showToast(Array.isArray(msg) ? msg.join(' ') : msg, 'error');
    } finally {
      setSubmitting(false);
    }
