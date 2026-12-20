import { useState, useEffect, useCallback } from 'react';
import { Link, useLocation } from 'react-router-dom';
import PropTypes from 'prop-types';
import { useAuth } from '../context/AuthContext';
import {
  fetchDashboard as requestDashboard,
  fetchRepositoryDashboard,
  linkDashboardRepository,
} from '../services/dashboardService';

const RISK_COLOR = {
  critical: 'danger',
  high:     'danger',
  medium:   'warning',
  low:      'success',
  info:     'info',
  '':       'secondary',
};

function StatCard({ label, value, icon, color, description, loading }) {
  return (
    <div className="col-12 col-sm-6 col-xl-4">
      <div className="card border-0 shadow-sm h-100">
        <div className="card-body p-4">
          <div className="d-flex align-items-center justify-content-between mb-3">
            <span className="text-secondary small fw-medium">{label}</span>
            <span className={`badge bg-${color}-subtle text-${color} p-2 rounded`}>
              <i className={`bi ${icon} fs-5`}></i>
            </span>
          </div>
          {loading ? (
            <div className="placeholder-glow">
              <span className="placeholder col-4 display-6"></span>
            </div>
          ) : (
            <div className={`display-6 fw-bold text-${color} mb-1`}>{value}</div>
          )}
          <p className="text-secondary small mb-0">{description}</p>
        </div>
      </div>
    </div>
  );
}

StatCard.propTypes = {
  label: PropTypes.string.isRequired,
  value: PropTypes.oneOfType([PropTypes.string, PropTypes.number]),
  icon: PropTypes.string.isRequired,
  color: PropTypes.string.isRequired,
  description: PropTypes.string.isRequired,
  loading: PropTypes.bool.isRequired,
};

export default function Dashboard() {
  const { currentUser } = useAuth();
  const location = useLocation();

  const [stats, setStats]     = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError]     = useState('');
  const [repositoryStats, setRepositoryStats] = useState(null);
  const [repositoryLoading, setRepositoryLoading] = useState(false);
  const [repositoryError, setRepositoryError] = useState('');
  const [repositoryName, setRepositoryName] = useState('');
  const [selectedRepositoryId, setSelectedRepositoryId] = useState('');

  const fetchDashboard = useCallback(async () => {
    if (!currentUser) { setLoading(false); return; }
    setLoading(true);
    setError('');
    try {
      setStats(await requestDashboard(currentUser));
    } catch (err) {
      setError(err.message || 'Could not load dashboard. Is the backend running?');
    } finally {
      setLoading(false);
    }
  }, [currentUser]);

  useEffect(() => { fetchDashboard(); }, [fetchDashboard]);

  const fetchRepositoryStats = useCallback(async () => {
    if (!currentUser) { setRepositoryStats(null); return; }
    setRepositoryLoading(true);
    setRepositoryError('');
    try {
      setRepositoryStats(await fetchRepositoryDashboard(currentUser, selectedRepositoryId));
    } catch (repositoryRequestError) {
      setRepositoryError(repositoryRequestError.message || 'Could not load repository statistics.');
    } finally {
      setRepositoryLoading(false);
    }
  }, [currentUser, selectedRepositoryId]);

  useEffect(() => { fetchRepositoryStats(); }, [fetchRepositoryStats]);

  const handleLinkRepository = useCallback(async (event) => {
    event.preventDefault();
    setRepositoryError('');
    try {
      await linkDashboardRepository(currentUser, repositoryName);
      setRepositoryName('');
      await fetchRepositoryStats();
    } catch (linkError) {
      setRepositoryError(linkError.message || 'Could not link the GitHub repository.');
    }
  }, [currentUser, fetchRepositoryStats, repositoryName]);

  const statCards = [
    {
      label:       'Total Reviews',
      value:       stats?.total_reviews   ?? 0,
      icon:        'bi-file-earmark-code',
      color:       'primary',
      description: 'All-time reviews submitted',
    },
    {
      label: 'Average Quality Score',
      value: stats?.average_quality_score == null
        ? '—'
        : `${Number(stats.average_quality_score).toFixed(1)}%`,
      icon: 'bi-graph-up',
      color: 'success',
      description: `${stats?.quality_scored_reviews ?? 0} scored reviews`,
    },
    {
      label:       'Issues Found',
      value:       stats?.total_issues == null ? '—' : stats.total_issues,
      icon:        'bi-exclamation-triangle',
      color:       'warning',
      description: stats?.issue_counts_complete === false
        ? 'Unavailable for some older reviews'
        : 'Total issues detected',
    },
    {
      label:       'Critical Issues',
      value:       stats?.critical_issues == null ? '—' : stats.critical_issues,
      icon:        'bi-x-octagon',
      color:       'danger',
      description: stats?.critical_counts_complete === false
        ? 'Unavailable for some older reviews'
        : 'High-severity findings',
    },
    {
      label: 'Team Standards',
      value: stats?.total_standards ?? 0,
      icon: 'bi-shield-check',
      color: 'primary',
      description: `${stats?.enabled_standards ?? 0} enabled · ${stats?.disabled_standards ?? 0} disabled`,
    },
    {
      label: 'Team Violations',
      value: stats?.team_standard_violations ?? 0,
      icon: 'bi-patch-exclamation',
      color: 'danger',
      description: 'Findings tied to enabled team standards',
    },
    {
      label:       'Accepted Suggestions',
      value:       stats?.accepted_count  ?? 0,
      icon:        'bi-check-circle',
      color:       'success',
      description: 'Suggestions acted on',
    },
    {
      label:       'Rejected Suggestions',
      value:       stats?.rejected_count  ?? 0,
      icon:        'bi-slash-circle',
      color:       'secondary',
      description: 'Suggestions dismissed',
    },
  ];

  return (
    <div className="p-4 p-md-5">
      {/* Page header */}
      <div className="d-flex align-items-start justify-content-between mb-5 flex-wrap gap-3">
        <div>
          <h4 className="fw-bold text-dark mb-1">Dashboard</h4>
          <p className="text-secondary small mb-0">Overview of your code review activity.</p>
        </div>
        <button
          className="btn btn-outline-secondary btn-sm"
          onClick={fetchDashboard}
          disabled={loading}
          title="Refresh dashboard"
        >
          <i className={`bi bi-arrow-clockwise me-1 ${loading ? 'spin' : ''}`}></i>
          Refresh
        </button>
      </div>

      {location.state?.accountWarning && (
        <div className="alert alert-warning small mb-4" role="status">
          <i className="bi bi-exclamation-triangle me-2"></i>
          Your account was created, but some profile details could not be saved.{' '}
          {location.state.accountWarning}
        </div>
      )}

      {/* Error */}
      {error && (
        <div className="alert alert-danger small mb-4">
          <i className="bi bi-exclamation-circle me-2"></i>{error}
        </div>
      )}

      {/* Not logged in */}
      {!currentUser && !loading && (
        <div className="alert alert-info small mb-4">
          <i className="bi bi-person-circle me-2"></i>
          Sign in to see your personal review statistics.
        </div>
      )}

      {/* Stat cards */}
      <div className="row g-4 mb-5">
        {statCards.map(({ label, value, icon, color, description }) => (
          <StatCard
            key={label}
            label={label}
            value={value}
            icon={icon}
            color={color}
            description={description}
            loading={loading}
          />
        ))}
      </div>

      <section className="card border-0 shadow-sm mb-5">
        <div className="card-body p-4">
          <div className="d-flex align-items-start justify-content-between flex-wrap gap-3 mb-3">
            <div>
              <h6 className="fw-semibold text-dark mb-1">Repository findings</h6>
              <p className="text-secondary small mb-0">
                Persisted CodeGuard PR findings from the last 30 days (UTC).
              </p>
            </div>
            <label className="small text-secondary">
              Repository
              <select
                className="form-select form-select-sm mt-1"
                value={selectedRepositoryId}
                onChange={(event) => setSelectedRepositoryId(event.target.value)}
                disabled={repositoryLoading}
              >
                <option value="">All linked repositories</option>
                {(repositoryStats?.available_repositories || repositoryStats?.repositories || []).map((repository) => (
                  <option key={repository.repository_id} value={repository.repository_id}>
                    {repository.repository_name || repository.full_name}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <form className="row g-2 align-items-end mb-3" onSubmit={handleLinkRepository}>
            <div className="col-12 col-md-6">
              <label htmlFor="github-repository-name" className="form-label small text-secondary mb-1">
                Link a GitHub repository
              </label>
              <input
                id="github-repository-name"
                className="form-control form-control-sm"
                value={repositoryName}
                onChange={(event) => setRepositoryName(event.target.value)}
                placeholder="owner/repository"
                maxLength={200}
              />
            </div>
            <div className="col-auto">
              <button
                type="submit"
                className="btn btn-outline-primary btn-sm"
                disabled={!currentUser || !repositoryName.trim() || repositoryLoading}
              >
                Link repository
              </button>
            </div>
          </form>

          {repositoryError && (
            <div className="alert alert-danger small py-2" role="alert">{repositoryError}</div>
          )}

          {repositoryLoading ? (
            <div className="text-secondary small">Loading repository findings…</div>
          ) : repositoryStats && (
            <>
              <div className="d-flex flex-wrap gap-3 mb-3">
                <span className="badge bg-primary-subtle text-primary">
                  {repositoryStats.total_findings} findings
                </span>
                {Object.entries(repositoryStats.severity_counts || {}).map(([severity, count]) => (
                  <span key={severity} className="small text-secondary text-capitalize">
                    {severity}: {count}
                  </span>
                ))}
              </div>

              {repositoryStats.repositories?.length ? (
                <div className="d-flex flex-column gap-4">
                  {repositoryStats.repositories.map((repository) => (
                    <section key={repository.repository_id}>
                      <div className="d-flex flex-wrap gap-3 align-items-center mb-2">
                        <strong className="small">{repository.repository_name}</strong>
                        <span className="badge bg-primary-subtle text-primary">
                          {repository.total_findings} findings
                        </span>
                        {Object.entries(repository.severity_counts || {}).map(([severity, count]) => (
                          <span key={severity} className="small text-secondary text-capitalize">
                            {severity}: {count}
                          </span>
                        ))}
                      </div>
                      {repository.hotspots?.length ? (
                        <div className="table-responsive">
                          <table className="table table-sm align-middle mb-0">
                            <thead>
                              <tr>
                                <th>Hotspot file</th>
                                <th className="text-end">Findings</th>
                                <th>Severity counts</th>
                              </tr>
                            </thead>
                            <tbody>
                              {repository.hotspots.map((hotspot) => (
                                <tr key={`${hotspot.repository_id}:${hotspot.file_path}`}>
                                  <td><code>{hotspot.file_path}</code></td>
                                  <td className="text-end">{hotspot.total_findings}</td>
                                  <td className="small text-secondary">
                                    {['critical', 'error', 'warning', 'info']
                                      .filter((severity) => hotspot.severity_counts?.[severity])
                                      .map((severity) => `${severity}: ${hotspot.severity_counts[severity]}`)
                                      .join(' · ') || '—'}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      ) : (
                        <p className="text-secondary small mb-0">No hotspot files in this 30-day window.</p>
                      )}
                    </section>
                  ))}
                </div>
              ) : (
                <p className="text-secondary small mb-0">
                  {repositoryStats.repositories?.length
                    ? 'No persisted findings in this 30-day window.'
                    : 'Link a repository to see its persisted PR findings.'}
                </p>
              )}
            </>
          )}
        </div>
      </section>

      {/* Recent reviews */}
      <div className="mb-5">
        <h6 className="fw-semibold text-dark mb-3">
          <i className="bi bi-clock-history me-2 text-primary"></i>
          Recent Reviews
        </h6>

        {loading && (
          <div className="text-center py-4">
            <div className="spinner-border spinner-border-sm text-primary" role="status">
              <span className="visually-hidden">Loading…</span>
            </div>
          </div>
        )}

        {!loading && stats?.recent_reviews?.length === 0 && (
          <div className="card border-0 shadow-sm">
            <div className="card-body text-center py-4">
              <i className="bi bi-inbox text-secondary fs-3 mb-2 d-block opacity-50"></i>
              <p className="text-secondary small mb-3">No reviews yet.</p>
              <Link to="/review" className="btn btn-primary btn-sm px-4">
                <i className="bi bi-code-slash me-2"></i>Start your first review
              </Link>
            </div>
          </div>
        )}

        {!loading && stats?.recent_reviews?.length > 0 && (
          <div className="card border-0 shadow-sm">
            <div className="table-responsive">
              <table className="table table-hover mb-0 align-middle small">
                <thead className="table-light">
                  <tr>
                    <th className="ps-4">Project</th>
                    <th>Language</th>
                    <th>Risk</th>
                    <th>Issues</th>
                    <th>Team Compliance</th>
                    <th>Date</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {stats.recent_reviews.map((rev) => {
                    const riskColor = RISK_COLOR[rev.overall_risk] ?? 'secondary';
                    const date = rev.created_at
                      ? new Date(rev.created_at).toLocaleDateString(undefined, {
                          month: 'short', day: 'numeric', year: 'numeric',
                        })
                      : '—';
                    return (
                      <tr key={rev.id}>
                        <td className="ps-4 fw-medium text-dark">
                          {rev.project_name || '—'}
                        </td>
                        <td>
                          <span className="badge bg-light text-secondary border">
                            {rev.language || '—'}
                          </span>
                        </td>
                        <td>
                          {rev.overall_risk ? (
                            <span className={`badge bg-${riskColor}-subtle text-${riskColor} text-capitalize`}>
                              {rev.overall_risk}
                            </span>
                          ) : <span className="text-muted">—</span>}
                        </td>
                        <td>
                          {rev.issues_count == null ? (
                            <span className="text-muted">—</span>
                          ) : (
                            <span className={`fw-medium ${rev.issues_count > 0 ? 'text-danger' : 'text-success'}`}>
                              {rev.issues_count}
                            </span>
                          )}
                        </td>
                        <td>
                          <span className={`badge ${rev.compliance_status === 'Compliant' ? 'bg-success-subtle text-success' : 'bg-danger-subtle text-danger'}`}>
                            {rev.compliance_status || 'Compliant'}
                          </span>
                        </td>
                        <td className="text-secondary">{date}</td>
                        <td className="pe-4">
                          <Link
                            to="/review"
                            className="btn btn-outline-primary btn-sm py-0 px-2"
                            style={{ fontSize: '0.72rem' }}
                          >
                            New Review
                          </Link>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>

      {/* Quick actions */}
      <div>
        <h6 className="fw-semibold text-dark mb-3">Quick actions</h6>
        <div className="d-flex gap-3 flex-wrap">
          <Link to="/review" className="btn btn-primary btn-sm px-4">
            <i className="bi bi-code-slash me-2"></i>New Review
          </Link>
          <Link to="/history" className="btn btn-outline-secondary btn-sm px-4">
            <i className="bi bi-clock-history me-2"></i>View History
          </Link>
        </div>
      </div>
    </div>
  );
}
