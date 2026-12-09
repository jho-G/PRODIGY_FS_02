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
  };

  const handleTaskStatusChange = async (taskId, newStatus) => {
    try {
      const notes = taskNotesDraft[taskId];
      await workflowTaskApi.updateStatus(taskId, newStatus, notes);
      showToast(`Task updated to ${TASK_STATUS_LABELS[newStatus] || newStatus}.`);
      if (selectedWorkflow) {
        await loadWorkflowDetail(selectedWorkflow.id);
      }
      await loadCoreData();
    } catch (err) {
      const msg = err.response?.data?.detail || 'Failed to update task.';
      showToast(Array.isArray(msg) ? msg.join(' ') : msg, 'error');
    }
  };

  const handleApproveTask = async (taskId) => {
    try {
      await workflowTaskApi.approve(taskId);
      showToast('Task approved.');
      if (selectedWorkflow) {
        await loadWorkflowDetail(selectedWorkflow.id);
      }
    } catch (err) {
      const msg = err.response?.data?.detail || 'Failed to approve task.';
      showToast(Array.isArray(msg) ? msg.join(' ') : msg, 'error');
    }
  };

  const handleUploadAttachment = async (taskId, file) => {
    if (!file) return;
    try {
      const formData = new FormData();
      formData.append('file', file);
      await workflowTaskApi.uploadAttachment(taskId, formData);
      showToast('Document uploaded successfully.');
      if (selectedWorkflow) {
        await loadWorkflowDetail(selectedWorkflow.id);
      }
      await loadCoreData();
    } catch (err) {
      const msg =
        err.response?.data?.file?.[0] ||
        err.response?.data?.detail ||
        'Failed to upload attachment.';
      showToast(msg, 'error');
    }
  };

  const handleDownloadAttachment = async (att) => {
    try {
      const blob = await workflowAttachmentApi.download(att.id);
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = att.file_name?.split('/').pop() || 'attachment';
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
    } catch {
      showToast('Failed to download attachment.', 'error');
    }
  };

  const handleCompleteWorkflow = async () => {
    if (!selectedWorkflow) return;
    try {
      await lifecycleApi.complete(selectedWorkflow.id);
      showToast('Workflow approved and marked completed.');
      await loadWorkflowDetail(selectedWorkflow.id);
      await loadCoreData();
    } catch (err) {
      const msg = err.response?.data?.detail || 'Cannot complete workflow.';
      showToast(Array.isArray(msg) ? msg.join(' ') : msg, 'error');
    }
  };

  const handleCancelWorkflow = async () => {
    if (!selectedWorkflow) return;
    const reason = window.prompt('Reason for cancelling this workflow:') || '';
    try {
      await lifecycleApi.cancel(selectedWorkflow.id, reason);
      showToast('Workflow cancelled.');
      await loadWorkflowDetail(selectedWorkflow.id);
      await loadCoreData();
    } catch (err) {
      const msg = err.response?.data?.detail || 'Failed to cancel workflow.';
      showToast(Array.isArray(msg) ? msg.join(' ') : msg, 'error');
    }
  };

  const handleDeactivateAccount = async (force = false) => {
    if (!selectedWorkflow) return;
    if (
      !window.confirm(
        `Deactivate user login and employee active status for ${selectedWorkflow.employee_name}? Historical records will be preserved.`
      )
    ) {
      return;
    }
    try {
      await lifecycleApi.deactivateAccount(selectedWorkflow.id, force);
      showToast('Employee account deactivated and recorded in audit trail.');
      await loadWorkflowDetail(selectedWorkflow.id);
      await loadCoreData();
    } catch (err) {
      const msg = err.response?.data?.detail || 'Account deactivation failed.';
      showToast(Array.isArray(msg) ? msg.join(' ') : msg, 'error');
    }
  };

  const handleAddTask = async (e) => {
    e.preventDefault();
    if (!selectedWorkflow) return;
    try {
      setSubmitting(true);
      await workflowTaskApi.create({
        workflow: selectedWorkflow.id,
        title: newTaskForm.title,
        description: newTaskForm.description,
        priority: newTaskForm.priority,
        due_date: newTaskForm.due_date || null,
        is_mandatory: newTaskForm.is_mandatory,
        requires_approval: newTaskForm.requires_approval,
      });
      showToast('Task added to workflow.');
      setShowTaskModal(false);
      setNewTaskForm({
        title: '',
        description: '',
        priority: 'MEDIUM',
        due_date: '',
        is_mandatory: true,
        requires_approval: false,
      });
      await loadWorkflowDetail(selectedWorkflow.id);
    } catch {
      showToast('Failed to add task.', 'error');
    } finally {
      setSubmitting(false);
    }
  };

  const handleSaveTemplate = async (e) => {
    e.preventDefault();
    try {
      setSubmitting(true);
      const payload = {
        ...templateForm,
        department: templateForm.department ? parseInt(templateForm.department, 10) : null,
        tasks: templateForm.tasks.filter((t) => t.title.trim()),
      };
      if (editingTemplate) {
        await workflowTemplateApi.update(editingTemplate.id, payload);
        showToast('Template updated.');
      } else {
        await workflowTemplateApi.create(payload);
        showToast('Template created.');
      }
      setShowTemplateModal(false);
      setEditingTemplate(null);
      await loadCoreData();
    } catch (err) {
      const msg = err.response?.data?.name?.[0] || 'Failed to save template.';
      showToast(msg, 'error');
    } finally {
      setSubmitting(false);
    }
  };

  const handleDeleteTemplate = async (tplId) => {
    if (!window.confirm('Delete this workflow template?')) return;
    try {
      await workflowTemplateApi.delete(tplId);
      showToast('Template deleted.');
      await loadCoreData();
    } catch {
      showToast('Failed to delete template.', 'error');
    }
  };

  const handleCheckDeadlines = async () => {
    try {
      const res = await lifecycleApi.checkDeadlines();
      showToast(
        `Deadline scan complete: ${res.overdue} overdue, ${res.approaching} approaching.`
      );
    } catch {
      showToast('Failed to scan task deadlines.', 'error');
    }
  };

  const renderTaskCard = (task) => (
    <div key={task.id} className="task-item-card">
      <div className="task-item-header">
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <strong>{task.title}</strong>
            <span className={`badge-mono ${task.status === 'COMPLETED' ? 'solid' : ''}`}>
              {TASK_STATUS_LABELS[task.status] || task.status}
            </span>
            <span className="badge-mono muted">{task.priority}</span>
            {task.is_mandatory && <span className="badge-mono outline">Mandatory</span>}
            {task.requires_approval && (
              <span className="badge-mono muted">
                {task.approved_at ? 'Approved' : 'Needs Approval'}
              </span>
            )}
            {task.is_overdue && (
              <span className="badge-mono solid">
                <AlertTriangle size={12} /> Overdue
              </span>
            )}
          </div>
          {task.description && (
            <p style={{ fontSize: '0.85rem', marginTop: 4 }}>{task.description}</p>
          )}
        </div>
      </div>

      <div className="task-item-meta">
        <span>Assignee: {task.assigned_to_name || task.assigned_role || 'Unassigned'}</span>
        <span>Due: {task.due_date || 'No deadline'}</span>
        {task.completed_at && (
          <span>
            Completed: {new Date(task.completed_at).toLocaleDateString()} by{' '}
            {task.completed_by_username}
          </span>
        )}
      </div>

      {task.completion_notes && (
        <div style={{ fontSize: '0.84rem', background: '#f4f4f5', padding: '8px 12px', borderRadius: 6 }}>
          <strong>Notes:</strong> {task.completion_notes}
        </div>
      )}

      {/* Attachments */}
      {task.attachments && task.attachments.length > 0 && (
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {task.attachments.map((att) => (
            <button
              key={att.id}
              type="button"
              className="btn btn-secondary"
              style={{ padding: '4px 10px', fontSize: '0.78rem' }}
              onClick={() => handleDownloadAttachment(att)}
            >
              <Download size={13} />
              <span>{att.file_name?.split('/').pop()}</span>
            </button>
          ))}
        </div>
      )}

      {/* Controls */}
      <div className="task-item-controls">
        <select
          className="lifecycle-select"
          value={task.status}
          onChange={(e) => handleTaskStatusChange(task.id, e.target.value)}
          aria-label={`Status for ${task.title}`}
        >
          <option value="PENDING">Pending</option>
          <option value="IN_PROGRESS">In Progress</option>
          <option value="COMPLETED">Completed</option>
          <option value="BLOCKED">Blocked</option>
        </select>

        <input
          type="text"
          placeholder="Add completion comment..."
          value={taskNotesDraft[task.id] ?? ''}
          onChange={(e) =>
            setTaskNotesDraft((prev) => ({ ...prev, [task.id]: e.target.value }))
          }
          style={{
            flex: 1,
            minWidth: 160,
            padding: '7px 10px',
            border: '1px solid var(--border-color)',
            borderRadius: 'var(--radius-md)',
            fontSize: '0.85rem',
          }}
        />

        <label className="btn btn-secondary" style={{ padding: '7px 12px', fontSize: '0.82rem' }}>
          <Upload size={14} />
          <span>Upload</span>
          <input
            type="file"
            hidden
            onChange={(e) => handleUploadAttachment(task.id, e.target.files?.[0])}
          />
        </label>

        {(isHR || isManager) &&
          task.requires_approval &&
          task.status === 'COMPLETED' &&
          !task.approved_at && (
            <button
              type="button"
              className="btn btn-primary"
              style={{ padding: '7px 12px', fontSize: '0.82rem' }}
              onClick={() => handleApproveTask(task.id)}
            >
              <CheckCircle2 size={14} />
              <span>Approve</span>
            </button>
          )}
      </div>
    </div>
  );

  return (
    <div className="lifecycle-page">
      <div className="lifecycle-header">
        <div>
          <h1>Employee Lifecycle</h1>
          <p>
            Manage employee onboarding, offboarding, checklists, approvals, and self-service tasks.
          </p>
        </div>

        {isHR && (
          <div className="lifecycle-actions">
            <button
              type="button"
              className="btn btn-secondary"
              onClick={handleCheckDeadlines}
            >
              <Clock size={16} />
              <span>Scan Deadlines</span>
            </button>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => setShowOffboardModal(true)}
            >
              <UserMinus size={16} />
              <span>Start Offboarding</span>
            </button>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => setShowOnboardModal(true)}
            >
              <UserPlus size={16} />
              <span>Start Onboarding</span>
            </button>
          </div>
        )}
      </div>

      {/* Navigation Tabs */}
      <div className="lifecycle-tabs">
        {(isHR || isManager) && (
          <button
            type="button"
            className={`lifecycle-tab ${tab === 'dashboard' ? 'active' : ''}`}
            onClick={() => {
              setSelectedWorkflow(null);
              navigate('/lifecycle');
              setTab('dashboard');
            }}
          >
            <GitPullRequest size={16} />
            <span>Dashboard</span>
          </button>
        )}
        <button
          type="button"
          className={`lifecycle-tab ${tab === 'workflows' ? 'active' : ''}`}
          onClick={() => {
            setSelectedWorkflow(null);
            navigate('/lifecycle');
            setTab('workflows');
          }}
        >
          <ClipboardList size={16} />
          <span>Workflows</span>
        </button>
        <button
          type="button"
          className={`lifecycle-tab ${tab === 'my-tasks' ? 'active' : ''}`}
          onClick={() => {
            setSelectedWorkflow(null);
            navigate('/lifecycle');
            setTab('my-tasks');
          }}
        >
          <CheckSquare size={16} />
          <span>My Tasks ({myTasks.length})</span>
        </button>
        {isHR && (
          <button
            type="button"
            className={`lifecycle-tab ${tab === 'templates' ? 'active' : ''}`}
            onClick={() => {
              setSelectedWorkflow(null);
              navigate('/lifecycle');
              setTab('templates');
            }}
          >
            <Layers size={16} />
            <span>Templates</span>
          </button>
        )}
      </div>

      {error && (
        <div className="lifecycle-card" style={{ borderColor: '#000' }}>
          <strong>Error:</strong> {error}
        </div>
      )}

      {loading && !selectedWorkflow && (
        <div className="lifecycle-empty">
          <Loader2 size={28} className="spin" />
          <p style={{ marginTop: 8 }}>Loading lifecycle workflows...</p>
        </div>
      )}

      {/* DASHBOARD TAB */}
      {!loading && tab === 'dashboard' && stats && (
        <>
          <div className="lifecycle-stats-grid">
            <div className="lifecycle-stat-card">
              <div className="lifecycle-stat-top">
                <span>Active Onboarding</span>
                <UserPlus size={16} />
              </div>
              <div className="lifecycle-stat-value">{stats.active_onboarding}</div>
            </div>
            <div className="lifecycle-stat-card">
              <div className="lifecycle-stat-top">
                <span>Active Offboarding</span>
                <UserMinus size={16} />
              </div>
              <div className="lifecycle-stat-value">{stats.active_offboarding}</div>
            </div>
            <div className="lifecycle-stat-card">
              <div className="lifecycle-stat-top">
                <span>Completed</span>
                <CheckCircle2 size={16} />
              </div>
              <div className="lifecycle-stat-value">{stats.completed_workflows}</div>
            </div>
            <div className="lifecycle-stat-card">
              <div className="lifecycle-stat-top">
                <span>Overdue Tasks</span>
                <AlertTriangle size={16} />
              </div>
              <div className="lifecycle-stat-value">{stats.overdue_tasks}</div>
            </div>
            <div className="lifecycle-stat-card">
              <div className="lifecycle-stat-top">
                <span>Pending Approvals</span>
                <Clock size={16} />
              </div>
              <div className="lifecycle-stat-value">{stats.pending_approvals}</div>
            </div>
            <div className="lifecycle-stat-card">
              <div className="lifecycle-stat-top">
                <span>Avg Completion</span>
                <FileText size={16} />
              </div>
              <div className="lifecycle-stat-value">{stats.average_completion_percentage}%</div>
            </div>
          </div>

          <div className="lifecycle-card">
            <h3 style={{ marginBottom: 14 }}>Recent Lifecycle Workflows</h3>
            {workflows.length === 0 ? (
              <div className="lifecycle-empty">No lifecycle workflows found.</div>
            ) : (
              <div className="lifecycle-table-wrap">
                <table className="lifecycle-table">
                  <thead>
                    <tr>
                      <th>Employee</th>
                      <th>Type</th>
                      <th>Status</th>
                      <th>Progress</th>
                      <th>Start Date</th>
                      <th>Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {workflows.slice(0, 8).map((wf) => (
                      <tr key={wf.id}>
                        <td>
                          <strong>{wf.employee_name}</strong>
                          <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)' }}>
                            {wf.employee_id_code} · {wf.department_name || 'No Dept'}
                          </div>
                        </td>
                        <td>
                          <span className="badge-mono outline">{wf.workflow_type_display}</span>
                        </td>
                        <td>
                          <span className={`badge-mono ${wf.status === 'COMPLETED' ? 'solid' : ''}`}>
                            {STATUS_LABELS[wf.status] || wf.status}
                          </span>
                        </td>
                        <td>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                            <div className="progress-bar-wrap">
                              <div
                                className="progress-bar-fill"
                                style={{ width: `${wf.completion_percentage}%` }}
                              />
                            </div>
                            <span>{wf.completion_percentage}%</span>
                          </div>
                        </td>
                        <td>{wf.start_date}</td>
                        <td>
                          <button
                            type="button"
                            className="btn btn-secondary"
                            style={{ padding: '6px 12px', fontSize: '0.82rem' }}
                            onClick={() => openWorkflowDetail(wf.id)}
                          >
                            View
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}

      {/* WORKFLOW LIST TAB */}
      {!loading && tab === 'workflows' && (
        <div className="lifecycle-card">
          <div className="lifecycle-filters">
            <div className="lifecycle-search-box">
              <Search size={16} />
              <input
                type="text"
                placeholder="Search employee, ID, position, reason..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>
            <select
              className="lifecycle-select"
              value={filterType}
              onChange={(e) => setFilterType(e.target.value)}
            >
              <option value="">All Types</option>
              <option value="ONBOARDING">Onboarding</option>
              <option value="OFFBOARDING">Offboarding</option>
            </select>
            <select
              className="lifecycle-select"
              value={filterStatus}
              onChange={(e) => setFilterStatus(e.target.value)}
            >
              <option value="">All Statuses</option>
              <option value="IN_PROGRESS">In Progress</option>
              <option value="PENDING_APPROVAL">Pending Approval</option>
              <option value="COMPLETED">Completed</option>
              <option value="CANCELLED">Cancelled</option>
            </select>
            <select
              className="lifecycle-select"
              value={filterDept}
              onChange={(e) => setFilterDept(e.target.value)}
            >
              <option value="">All Departments</option>
              {departments.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name}
                </option>
              ))}
            </select>
          </div>

          {workflows.length === 0 ? (
            <div className="lifecycle-empty">No matching workflows found.</div>
          ) : (
            <div className="lifecycle-table-wrap">
              <table className="lifecycle-table">
                <thead>
                  <tr>
                    <th>Employee</th>
                    <th>Type</th>
                    <th>Status</th>
                    <th>Progress</th>
                    <th>Overdue</th>
                    <th>Target / LWD</th>
                    <th>Action</th>
                  </tr>
                </thead>
                <tbody>
                  {workflows.map((wf) => (
                    <tr key={wf.id}>
                      <td>
                        <strong>{wf.employee_name}</strong>
                        <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)' }}>
                          {wf.employee_id_code} · {wf.employee_position}
                        </div>
                      </td>
                      <td>
                        <span className="badge-mono outline">{wf.workflow_type_display}</span>
                      </td>
                      <td>
                        <span className={`badge-mono ${wf.status === 'COMPLETED' ? 'solid' : ''}`}>
                          {STATUS_LABELS[wf.status] || wf.status}
                        </span>
                      </td>
                      <td>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <div className="progress-bar-wrap">
                            <div
                              className="progress-bar-fill"
                              style={{ width: `${wf.completion_percentage}%` }}
                            />
                          </div>
                          <span>
                            {wf.completed_tasks}/{wf.total_tasks} ({wf.completion_percentage}%)
                          </span>
                        </div>
                      </td>
                      <td>{wf.overdue_tasks}</td>
                      <td>{wf.last_working_day || wf.target_completion_date || '—'}</td>
                      <td>
                        <button
                          type="button"
                          className="btn btn-secondary"
                          style={{ padding: '6px 12px', fontSize: '0.82rem' }}
                          onClick={() => openWorkflowDetail(wf.id)}
                        >
                          Details
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* WORKFLOW DETAIL VIEW */}
      {tab === 'detail' && selectedWorkflow && (
        <>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 12 }}>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => {
                setSelectedWorkflow(null);
                navigate('/lifecycle');
                setTab(isHR || isManager ? 'workflows' : 'my-tasks');
              }}
            >
              <ArrowLeft size={16} />
              <span>Back</span>
            </button>

            {isHR && selectedWorkflow.status !== 'COMPLETED' && selectedWorkflow.status !== 'CANCELLED' && (
              <div className="lifecycle-actions">
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={() => setShowTaskModal(true)}
                >
                  <Plus size={16} />
                  <span>Add Task</span>
                </button>
                <button
                  type="button"
                  className="btn btn-secondary"
                  onClick={handleCancelWorkflow}
                >
                  Cancel Workflow
                </button>
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={handleCompleteWorkflow}
                >
                  <CheckCircle2 size={16} />
                  <span>Approve & Complete</span>
                </button>
              </div>
            )}
          </div>

          <div className="lifecycle-card">
            <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 16 }}>
              <div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                  <h2>{selectedWorkflow.employee_name}</h2>
                  <span className="badge-mono outline">{selectedWorkflow.workflow_type_display}</span>
                  <span className={`badge-mono ${selectedWorkflow.status === 'COMPLETED' ? 'solid' : ''}`}>
                    {STATUS_LABELS[selectedWorkflow.status]}
                  </span>
                </div>
                <p style={{ marginTop: 6, fontSize: '0.9rem' }}>
                  {selectedWorkflow.employee_id_code} · {selectedWorkflow.employee_position} ·{' '}
                  {selectedWorkflow.department_name || 'No Department'}
                  {selectedWorkflow.manager_name ? ` · Manager: ${selectedWorkflow.manager_name}` : ''}
                </p>
                {selectedWorkflow.reason && (
                  <p style={{ marginTop: 4, fontSize: '0.88rem' }}>
                    <strong>Reason:</strong> {selectedWorkflow.reason}
                  </p>
                )}
              </div>

              <div style={{ minWidth: 220 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.85rem', marginBottom: 6 }}>
                  <span>Overall Progress</span>
                  <strong>
                    {selectedWorkflow.completed_tasks}/{selectedWorkflow.total_tasks} (
                    {selectedWorkflow.completion_percentage}%)
                  </strong>
                </div>
                <div className="progress-bar-wrap" style={{ height: 10 }}>
                  <div
                    className="progress-bar-fill"
                    style={{ width: `${selectedWorkflow.completion_percentage}%` }}
                  />
                </div>
                <div style={{ fontSize: '0.78rem', color: 'var(--text-muted)', marginTop: 6 }}>
                  Start: {selectedWorkflow.start_date} ·{' '}
                  {selectedWorkflow.last_working_day
                    ? `LWD: ${selectedWorkflow.last_working_day}`
                    : `Target: ${selectedWorkflow.target_completion_date || '—'}`}
                </div>
              </div>
            </div>

            {isAdmin &&
              selectedWorkflow.workflow_type === 'OFFBOARDING' &&
              selectedWorkflow.status !== 'CANCELLED' && (
                <div
                  style={{
                    marginTop: 16,
                    paddingTop: 14,
                    borderTop: '1px solid var(--border-color)',
                    display: 'flex',
                    justifyContent: 'space-between',
                    alignItems: 'center',
                    flexWrap: 'wrap',
                    gap: 12,
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: '0.88rem' }}>
                    <ShieldAlert size={18} />
                    <span>
                      {selectedWorkflow.account_deactivated
                        ? `Account deactivated on ${new Date(
                            selectedWorkflow.account_deactivated_at
                          ).toLocaleDateString()} by ${selectedWorkflow.account_deactivated_by_username}`
                        : 'Account is still active. Deactivation is an authorized Admin-only action.'}
                    </span>
                  </div>
                  {!selectedWorkflow.account_deactivated && (
                    <button
                      type="button"
                      className="btn btn-primary"
                      onClick={() => handleDeactivateAccount(false)}
                    >
                      Deactivate Account
                    </button>
                  )}
                </div>
              )}
          </div>

          {offboardingSummary && (
            <div className="lifecycle-card">
              <h3 style={{ marginBottom: 12 }}>HR Offboarding Settlement Summary</h3>
              <div className="lifecycle-stats-grid">
                <div className="lifecycle-stat-card">
                  <div className="lifecycle-stat-top">Annual Leave Remaining</div>
                  <div className="lifecycle-stat-value">
                    {offboardingSummary.annual_leave_remaining}d
                  </div>
                </div>
                <div className="lifecycle-stat-card">
                  <div className="lifecycle-stat-top">Comp-Off Balance</div>
                  <div className="lifecycle-stat-value">{offboardingSummary.comp_off_days}d</div>
                </div>
                <div className="lifecycle-stat-card">
                  <div className="lifecycle-stat-top">Pending Leave Requests</div>
                  <div className="lifecycle-stat-value">
                    {offboardingSummary.pending_leave_requests}
                  </div>
                </div>
                <div className="lifecycle-stat-card">
                  <div className="lifecycle-stat-top">Latest Payslip</div>
                  <div className="lifecycle-stat-value" style={{ fontSize: '1.1rem' }}>
                    {offboardingSummary.latest_payslip
                      ? `${offboardingSummary.latest_payslip.currency} ${offboardingSummary.latest_payslip.net_pay}`
                      : 'None'}
                  </div>
                </div>
              </div>
            </div>
          )}

          <div className="workflow-detail-grid">
            <div className="lifecycle-card">
              <h3 style={{ marginBottom: 14 }}>
                Tasks Checklist ({selectedWorkflow.tasks?.length || 0})
              </h3>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                {selectedWorkflow.tasks?.map(renderTaskCard)}
              </div>
            </div>

            <div className="lifecycle-card">
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 14 }}>
                <History size={18} />
                <h3>Activity History</h3>
              </div>
              <div className="audit-timeline">
                {selectedWorkflow.audit_logs?.length ? (
                  selectedWorkflow.audit_logs.map((log) => (
                    <div key={log.id} className="audit-entry">
                      <div>
                        <strong>{log.action.replace(/_/g, ' ')}</strong>
                        {log.actor_username && ` by ${log.actor_username}`}
                      </div>
                      {log.details && <div style={{ color: 'var(--text-secondary)' }}>{log.details}</div>}
                      <div className="audit-entry-time">
                        {new Date(log.created_at).toLocaleString()}
                      </div>
                    </div>
                  ))
                ) : (
                  <p>No audit logs recorded yet.</p>
                )}
              </div>
            </div>
          </div>
        </>
      )}

      {/* MY TASKS / SELF-SERVICE TAB */}
      {!loading && tab === 'my-tasks' && (
        <div className="lifecycle-card">
          <div style={{ marginBottom: 16 }}>
            <h3>My Lifecycle Tasks ({role})</h3>
            <p style={{ fontSize: '0.88rem' }}>
              View your assigned onboarding/offboarding tasks, upload required documents, and update progress.
            </p>
          </div>
          {myTasks.length === 0 ? (
            <div className="lifecycle-empty">You have no assigned lifecycle tasks.</div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              {myTasks.map(renderTaskCard)}
            </div>
          )}
        </div>
      )}

      {/* TEMPLATES TAB */}
      {!loading && tab === 'templates' && isHR && (
        <div className="lifecycle-card">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
            <h3>Reusable Workflow Templates</h3>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => {
                setEditingTemplate(null);
                setTemplateForm({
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
                setShowTemplateModal(true);
              }}
            >
              <Plus size={16} />
              <span>New Template</span>
            </button>
          </div>

          {templates.length === 0 ? (
            <div className="lifecycle-empty">
              No custom templates created yet. Built-in default checklists are used automatically.
            </div>
          ) : (
            <div className="lifecycle-table-wrap">
              <table className="lifecycle-table">
                <thead>
                  <tr>
                    <th>Name</th>
                    <th>Type</th>
                    <th>Department</th>
                    <th>Job Role</th>
                    <th>Tasks</th>
                    <th>Status</th>
                    <th>Actions</th>
                  </tr>
                </thead>
                <tbody>
                  {templates.map((tpl) => (
                    <tr key={tpl.id}>
                      <td>
                        <strong>{tpl.name}</strong>
                      </td>
                      <td>
                        <span className="badge-mono outline">{tpl.workflow_type_display}</span>
                      </td>
                      <td>{tpl.department_name || 'All Departments'}</td>
                      <td>{tpl.job_role || 'All Roles'}</td>
                      <td>{tpl.tasks?.length || 0}</td>
                      <td>
                        <span className={`badge-mono ${tpl.is_active ? 'solid' : 'muted'}`}>
                          {tpl.is_active ? 'Active' : 'Inactive'}
                        </span>
                      </td>
                      <td>
                        <div style={{ display: 'flex', gap: 8 }}>
                          <button
                            type="button"
                            className="btn btn-secondary"
                            style={{ padding: '5px 10px', fontSize: '0.8rem' }}
                            onClick={() => {
                              setEditingTemplate(tpl);
                              setTemplateForm({
                                name: tpl.name,
                                workflow_type: tpl.workflow_type,
                                department: tpl.department || '',
                                job_role: tpl.job_role || '',
                                description: tpl.description || '',
                                is_active: tpl.is_active,
                                is_default: tpl.is_default,
                                tasks: tpl.tasks?.length
                                  ? tpl.tasks
                                  : [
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
                              setShowTemplateModal(true);
                            }}
                          >
                            Edit
                          </button>
                          <button
                            type="button"
                            className="btn btn-secondary"
                            style={{ padding: '5px 10px', fontSize: '0.8rem' }}
                            onClick={() => handleDeleteTemplate(tpl.id)}
                          >
                            <Trash2 size={14} />
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}

      {/* INITIATE ONBOARDING MODAL */}
      {showOnboardModal && (
        <div className="lifecycle-modal-backdrop">
          <div className="lifecycle-modal">
            <div className="lifecycle-modal-header">
              <h3>Initiate Employee Onboarding</h3>
              <button type="button" className="btn btn-secondary" onClick={() => setShowOnboardModal(false)}>
                <X size={16} />
              </button>
            </div>
            <form onSubmit={handleInitiateOnboarding}>
              <div className="lifecycle-form-group">
                <label>Employee *</label>
                <select
                  required
                  value={onboardForm.employee}
                  onChange={(e) => setOnboardForm({ ...onboardForm, employee: e.target.value })}
                >
                  <option value="">Select employee...</option>
                  {employees.map((emp) => (
                    <option key={emp.id} value={emp.id}>
                      {emp.employee_id} - {emp.first_name} {emp.last_name} ({emp.position})
                    </option>
                  ))}
                </select>
              </div>
              <div className="lifecycle-form-group">
                <label>Template (Optional — auto-selects by department/role)</label>
                <select
                  value={onboardForm.template}
                  onChange={(e) => setOnboardForm({ ...onboardForm, template: e.target.value })}
                >
                  <option value="">Auto-select / Built-in default</option>
                  {templates
                    .filter((t) => t.workflow_type === 'ONBOARDING' && t.is_active)
                    .map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.name}
                      </option>
                    ))}
                </select>
              </div>
              <div className="lifecycle-form-group">
                <label>Start Date</label>
                <input
                  type="date"
                  value={onboardForm.start_date}
                  onChange={(e) => setOnboardForm({ ...onboardForm, start_date: e.target.value })}
                />
              </div>
              <div className="lifecycle-form-group">
                <label>Reason</label>
                <input
                  type="text"
                  value={onboardForm.reason}
                  onChange={(e) => setOnboardForm({ ...onboardForm, reason: e.target.value })}
                />
              </div>
              <div className="lifecycle-form-group">
                <label>Notes</label>
                <textarea
                  rows={3}
                  value={onboardForm.notes}
                  onChange={(e) => setOnboardForm({ ...onboardForm, notes: e.target.value })}
                />
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
                <button type="button" className="btn btn-secondary" onClick={() => setShowOnboardModal(false)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={submitting}>
                  {submitting ? 'Starting...' : 'Initiate Onboarding'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* INITIATE OFFBOARDING MODAL */}
      {showOffboardModal && (
        <div className="lifecycle-modal-backdrop">
          <div className="lifecycle-modal">
            <div className="lifecycle-modal-header">
              <h3>Initiate Employee Offboarding</h3>
              <button type="button" className="btn btn-secondary" onClick={() => setShowOffboardModal(false)}>
                <X size={16} />
              </button>
            </div>
            <form onSubmit={handleInitiateOffboarding}>
              <div className="lifecycle-form-group">
                <label>Employee *</label>
                <select
                  required
                  value={offboardForm.employee}
                  onChange={(e) => setOffboardForm({ ...offboardForm, employee: e.target.value })}
                >
                  <option value="">Select employee...</option>
                  {employees.map((emp) => (
                    <option key={emp.id} value={emp.id}>
                      {emp.employee_id} - {emp.first_name} {emp.last_name} ({emp.position})
                    </option>
                  ))}
                </select>
              </div>
              <div className="lifecycle-form-group">
                <label>Departure Reason *</label>
                <input
                  type="text"
                  required
                  placeholder="e.g., Voluntary resignation, Retirement, End of contract"
                  value={offboardForm.reason}
                  onChange={(e) => setOffboardForm({ ...offboardForm, reason: e.target.value })}
                />
              </div>
              <div className="lifecycle-form-group">
                <label>Last Working Day *</label>
                <input
                  type="date"
                  required
                  value={offboardForm.last_working_day}
                  onChange={(e) =>
                    setOffboardForm({ ...offboardForm, last_working_day: e.target.value })
                  }
                />
              </div>
              <div className="lifecycle-form-group">
                <label>Template (Optional)</label>
                <select
                  value={offboardForm.template}
                  onChange={(e) => setOffboardForm({ ...offboardForm, template: e.target.value })}
                >
                  <option value="">Auto-select / Built-in default</option>
                  {templates
                    .filter((t) => t.workflow_type === 'OFFBOARDING' && t.is_active)
                    .map((t) => (
                      <option key={t.id} value={t.id}>
                        {t.name}
                      </option>
                    ))}
                </select>
              </div>
              <div className="lifecycle-form-group">
                <label>Notes</label>
                <textarea
                  rows={3}
                  value={offboardForm.notes}
                  onChange={(e) => setOffboardForm({ ...offboardForm, notes: e.target.value })}
                />
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
                <button type="button" className="btn btn-secondary" onClick={() => setShowOffboardModal(false)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={submitting}>
                  {submitting ? 'Starting...' : 'Initiate Offboarding'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* ADD TASK MODAL */}
      {showTaskModal && (
        <div className="lifecycle-modal-backdrop">
          <div className="lifecycle-modal">
            <div className="lifecycle-modal-header">
              <h3>Add Workflow Task</h3>
              <button type="button" className="btn btn-secondary" onClick={() => setShowTaskModal(false)}>
                <X size={16} />
              </button>
            </div>
            <form onSubmit={handleAddTask}>
              <div className="lifecycle-form-group">
                <label>Task Title *</label>
                <input
                  type="text"
                  required
                  value={newTaskForm.title}
                  onChange={(e) => setNewTaskForm({ ...newTaskForm, title: e.target.value })}
                />
              </div>
              <div className="lifecycle-form-group">
                <label>Description</label>
                <textarea
                  rows={2}
                  value={newTaskForm.description}
                  onChange={(e) =>
                    setNewTaskForm({ ...newTaskForm, description: e.target.value })
                  }
                />
              </div>
              <div className="lifecycle-form-group">
                <label>Priority</label>
                <select
                  value={newTaskForm.priority}
                  onChange={(e) => setNewTaskForm({ ...newTaskForm, priority: e.target.value })}
                >
                  <option value="LOW">Low</option>
                  <option value="MEDIUM">Medium</option>
                  <option value="HIGH">High</option>
                  <option value="CRITICAL">Critical</option>
                </select>
              </div>
              <div className="lifecycle-form-group">
                <label>Due Date</label>
                <input
                  type="date"
                  value={newTaskForm.due_date}
                  onChange={(e) => setNewTaskForm({ ...newTaskForm, due_date: e.target.value })}
                />
              </div>
              <div style={{ display: 'flex', gap: 16, marginBottom: 14 }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={newTaskForm.is_mandatory}
                    onChange={(e) =>
                      setNewTaskForm({ ...newTaskForm, is_mandatory: e.target.checked })
                    }
                  />
                  Mandatory
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={newTaskForm.requires_approval}
                    onChange={(e) =>
                      setNewTaskForm({ ...newTaskForm, requires_approval: e.target.checked })
                    }
                  />
                  Requires Approval
                </label>
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
                <button type="button" className="btn btn-secondary" onClick={() => setShowTaskModal(false)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={submitting}>
                  Add Task
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* TEMPLATE MODAL */}
      {showTemplateModal && (
        <div className="lifecycle-modal-backdrop">
          <div className="lifecycle-modal" style={{ maxWidth: 720 }}>
            <div className="lifecycle-modal-header">
              <h3>{editingTemplate ? 'Edit Workflow Template' : 'Create Workflow Template'}</h3>
              <button type="button" className="btn btn-secondary" onClick={() => setShowTemplateModal(false)}>
                <X size={16} />
              </button>
            </div>
            <form onSubmit={handleSaveTemplate}>
              <div className="lifecycle-form-group">
                <label>Template Name *</label>
                <input
                  type="text"
                  required
                  value={templateForm.name}
                  onChange={(e) => setTemplateForm({ ...templateForm, name: e.target.value })}
                />
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
                <div className="lifecycle-form-group">
                  <label>Workflow Type</label>
                  <select
                    value={templateForm.workflow_type}
                    onChange={(e) =>
                      setTemplateForm({ ...templateForm, workflow_type: e.target.value })
                    }
                  >
                    <option value="ONBOARDING">Onboarding</option>
                    <option value="OFFBOARDING">Offboarding</option>
                  </select>
                </div>
                <div className="lifecycle-form-group">
                  <label>Department (Optional)</label>
                  <select
                    value={templateForm.department}
                    onChange={(e) =>
                      setTemplateForm({ ...templateForm, department: e.target.value })
                    }
                  >
                    <option value="">All Departments</option>
                    {departments.map((d) => (
                      <option key={d.id} value={d.id}>
                        {d.name}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <div className="lifecycle-form-group">
                <label>Job Role Filter (Optional)</label>
                <input
                  type="text"
                  placeholder="e.g. Software Engineer"
                  value={templateForm.job_role}
                  onChange={(e) => setTemplateForm({ ...templateForm, job_role: e.target.value })}
                />
              </div>

              <div style={{ marginBottom: 14 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                  <strong>Template Tasks</strong>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    style={{ padding: '4px 10px', fontSize: '0.8rem' }}
                    onClick={() =>
                      setTemplateForm({
                        ...templateForm,
                        tasks: [
                          ...templateForm.tasks,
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
                      })
                    }
                  >
                    + Add Task
                  </button>
                </div>
                {templateForm.tasks.map((t, idx) => (
                  <div
                    key={idx}
                    style={{
                      border: '1px solid var(--border-color)',
                      borderRadius: 8,
                      padding: 10,
                      marginBottom: 8,
                      display: 'grid',
                      gridTemplateColumns: '2fr 1fr 1fr auto',
                      gap: 8,
                      alignItems: 'center',
                    }}
                  >
                    <input
                      type="text"
                      placeholder="Task title"
                      value={t.title}
                      onChange={(e) => {
                        const updated = [...templateForm.tasks];
                        updated[idx] = { ...t, title: e.target.value };
                        setTemplateForm({ ...templateForm, tasks: updated });
                      }}
                    />
                    <select
                      value={t.default_assignee_role}
                      onChange={(e) => {
                        const updated = [...templateForm.tasks];
                        updated[idx] = { ...t, default_assignee_role: e.target.value };
                        setTemplateForm({ ...templateForm, tasks: updated });
                      }}
                    >
                      <option value="HR">HR</option>
                      <option value="ADMIN">Admin</option>
                      <option value="MANAGER">Manager</option>
                      <option value="EMPLOYEE">Employee</option>
                    </select>
                    <input
                      type="number"
                      min={0}
                      value={t.due_days_offset}
                      onChange={(e) => {
                        const updated = [...templateForm.tasks];
                        updated[idx] = {
                          ...t,
                          due_days_offset: parseInt(e.target.value, 10) || 0,
                        };
                        setTemplateForm({ ...templateForm, tasks: updated });
                      }}
                    />
                    <button
                      type="button"
                      className="btn btn-secondary"
                      style={{ padding: '6px 8px' }}
                      onClick={() => {
                        const updated = templateForm.tasks.filter((_, i) => i !== idx);
                        setTemplateForm({ ...templateForm, tasks: updated });
                      }}
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                ))}
              </div>

              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10 }}>
                <button type="button" className="btn btn-secondary" onClick={() => setShowTemplateModal(false)}>
                  Cancel
                </button>
                <button type="submit" className="btn btn-primary" disabled={submitting}>
                  {submitting ? 'Saving...' : 'Save Template'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {toast && (
        <div className={`lifecycle-toast ${toast.type === 'error' ? 'error' : ''}`}>
          <span>{toast.message}</span>
        </div>
      )}
    </div>
  );
}
