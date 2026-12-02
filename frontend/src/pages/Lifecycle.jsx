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
