
import { useState, useEffect, useCallback } from 'react';
import { Link, useLocation } from 'react-router-dom';
import PropTypes from 'prop-types';
import { useAuth } from '../context/AuthContext';
import { useLanguage } from '../context/LanguageContext';
import { fetchDashboard as requestDashboard } from '../services/dashboardService';

const RISK_COLOR = {
  critical: 'danger',
  high: 'danger',
  medium: 'warning',
  low: 'success',
  info: 'info',
  '': 'secondary',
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
  const { t, language } = useLanguage();
  const { currentUser } = useAuth();
  const location = useLocation();

  const [stats, setStats] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const fetchDashboard = useCallback(async () => {
    if (!currentUser) {
      setLoading(false);
      return;
    }

    setLoading(true);
    setError('');

    try {
      setStats(await requestDashboard(currentUser));
    } catch (err) {
      setError(err.message || t('dashboardError'));
    } finally {
      setLoading(false);
    }
  }, [currentUser, t]);

  useEffect(() => {
    fetchDashboard();
  }, [fetchDashboard]);

  const statCards = [
    {
      label: t('totalReviews'),
      value: stats?.total_reviews ?? 0,
      icon: 'bi-file-earmark-code',
      color: 'primary',
      description: t('allReviews'),
    },
    {
      label: t('averageScore'),
      value: stats?.average_quality_score == null
        ? '—'
        : `${Number(stats.average_quality_score).toFixed(1)}%`,
      icon: 'bi-graph-up',
      color: 'success',
      description: `${stats?.quality_scored_reviews ?? 0} ${t('scoredReviews')}`,
    },
    {
      label: t('issuesFound'),
      value: stats?.total_issues == null ? '—' : stats.total_issues,
      icon: 'bi-exclamation-triangle',
      color: 'warning',
      description: stats?.issue_counts_complete === false
        ? t('unavailable')
        : t('totalIssues'),
    },
    {
      label: t('criticalIssues'),
      value: stats?.critical_issues == null ? '—' : stats.critical_issues,
      icon: 'bi-x-octagon',
      color: 'danger',
      description: stats?.critical_counts_complete === false
        ? t('unavailable')
        : t('highSeverity'),
    },
    {
      label: t('teamStandardsCount'),
      value: stats?.total_standards ?? 0,
      icon: 'bi-shield-check',
      color: 'primary',
      description: `${stats?.enabled_standards ?? 0} ${t('enabled')} · ${stats?.disabled_standards ?? 0} ${t('disabled')}`,
    },
    {
      label: t('teamViolations'),
      value: stats?.team_standard_violations ?? 0,
      icon: 'bi-patch-exclamation',
      color: 'danger',
      description: t('teamFindings'),
    },
    {
      label: t('accepted'),
      value: stats?.accepted_count ?? 0,
      icon: 'bi-check-circle',
      color: 'success',
      description: t('actedOn'),
    },
    {
      label: t('rejected'),
      value: stats?.rejected_count ?? 0,
      icon: 'bi-slash-circle',
      color: 'secondary',
      description: t('dismissed'),
    },
  ];

  const dateLocale = language === 'hi'
    ? 'hi-IN'
    : language === 'te'
      ? 'te-IN'
      : 'en-IN';

  const translateRisk = (risk) => {
    const riskLabels = {
      critical: 'critical',
      high: 'high',
      medium: 'medium',
      low: 'low',
      info: 'info',
    };
    return riskLabels[risk] ? t(riskLabels[risk]) : risk;
  };

  return (
    <div className="p-3 p-md-5">

      {/* Dashboard heading */}
      <div className="d-flex align-items-start justify-content-between mb-5 flex-wrap gap-3">
        <div>
          <h4 className="fw-bold text-dark mb-1">{t('dashboard')}</h4>
          <p className="text-secondary small mb-0">{t('overview')}</p>
        </div>

        <button
          className="btn btn-outline-secondary btn-sm"
          onClick={fetchDashboard}
          disabled={loading}
          title={t('refresh')}
        >
          <i className={`bi bi-arrow-clockwise me-1 ${loading ? 'spin' : ''}`}></i>
          {t('refresh')}
        </button>
      </div>

      {/* Account warning */}
      {location.state?.accountWarning && (
        <div className="alert alert-warning small mb-4" role="status">
          <i className="bi bi-exclamation-triangle me-2"></i>
          {t('accountWarning')} {location.state.accountWarning}
        </div>
      )}

      {/* Error */}
      {error && (
        <div className="alert alert-danger small mb-4">
          <i className="bi bi-exclamation-circle me-2"></i>
          {error}
        </div>
      )}

      {/* Login message */}
      {!currentUser && !loading && (
        <div className="alert alert-info small mb-4">
          <i className="bi bi-person-circle me-2"></i>
          {t('signInStats')}
        </div>
      )}

      {/* Statistics cards */}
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

      {/* Repository quality */}
      <div className="mb-5">
        <h6 className="fw-semibold text-dark mb-3">
          <i className="bi bi-activity me-2 text-primary"></i>
          {t('repositoryQuality')}
        </h6>

        <p className="text-secondary small">{t('last30Days')}</p>

        <div className="row g-3 mb-4">
          <div className="col-12 col-md-4">
            <div className="card border-0 shadow-sm h-100">
              <div className="card-body">
                <div className="text-secondary small">{t('issuesLast30')}</div>
                <div className="display-6 fw-bold text-danger">
                  {stats?.quality_summary?.total_issues ?? 0}
                </div>
              </div>
            </div>
          </div>

          <div className="col-12 col-md-4">
            <div className="card border-0 shadow-sm h-100">
              <div className="card-body">
                <div className="text-secondary small">{t('projectsAnalyzed')}</div>
                <div className="display-6 fw-bold text-primary">
                  {stats?.quality_summary?.projects?.length ?? 0}
                </div>
              </div>
            </div>
          </div>

          <div className="col-12 col-md-4">
            <div className="card border-0 shadow-sm h-100">
              <div className="card-body">
                <div className="text-secondary small">{t('hotspotFiles')}</div>
                <div className="display-6 fw-bold text-warning">
                  {stats?.quality_summary?.top_hotspot_files?.length ?? 0}
                </div>
              </div>
            </div>
          </div>
        </div>

        {/* Daily issue trend */}
        <div className="row g-4">
          <div className="col-12 col-lg-7">
            <div className="card border-0 shadow-sm h-100">
              <div className="card-body">
                <h6 className="fw-semibold mb-3">{t('dailyTrend')}</h6>

                {stats?.quality_summary?.daily_issues?.length ? (
                  <div className="table-responsive">
                    <table className="table table-sm align-middle mb-0">
                      <thead>
                        <tr>
                          <th>{t('date')}</th>
                          <th className="text-end">{t('issues')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {stats.quality_summary.daily_issues.slice(-7).map((day) => (
                          <tr key={day.date}>
                            <td>{day.date}</td>
                            <td className="text-end fw-semibold">{day.issues}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="text-secondary small mb-0">{t('noAnalysis')}</p>
                )}
              </div>
            </div>
          </div>

          {/* Hotspot files */}
          <div className="col-12 col-lg-5">
            <div className="card border-0 shadow-sm h-100">
              <div className="card-body">
                <h6 className="fw-semibold mb-3">{t('topHotspots')}</h6>

                {stats?.quality_summary?.top_hotspot_files?.length ? (
                  <ol className="list-group list-group-numbered list-group-flush">
                    {stats.quality_summary.top_hotspot_files.map((file, index) => (
                      <li
                        key={`${file.project_name}-${file.path}-${index}`}
                        className="list-group-item px-0"
                      >
                        <div className="fw-medium text-break">{file.path}</div>
                        <div className="d-flex justify-content-between text-secondary small">
                          <span>{file.project_name}</span>
                          <span>{file.issues} {t('issues')}</span>
                        </div>
                      </li>
                    ))}
                  </ol>
                ) : (
                  <p className="text-secondary small mb-0">{t('noHotspots')}</p>
                )}
              </div>
            </div>
          </div>
        </div>

        <p className="text-secondary mt-2" style={{ fontSize: '0.75rem' }}>
          {t('analysisNote')}
        </p>
      </div>

      {/* Recent reviews */}
      <div className="mb-5">
        <h6 className="fw-semibold text-dark mb-3">
          <i className="bi bi-clock-history me-2 text-primary"></i>
          {t('recentReviews')}
        </h6>

        {loading && (
          <div className="text-center py-4">
            <div className="spinner-border spinner-border-sm text-primary" role="status">
              <span className="visually-hidden">{t('loading')}</span>
            </div>
          </div>
        )}

        {!loading && stats?.recent_reviews?.length === 0 && (
          <div className="card border-0 shadow-sm">
            <div className="card-body text-center py-4">
              <i className="bi bi-inbox text-secondary fs-3 mb-2 d-block opacity-50"></i>
              <p className="text-secondary small mb-3">{t('noReviews')}</p>
              <Link to="/review" className="btn btn-primary btn-sm px-4">
                <i className="bi bi-code-slash me-2"></i>
                {t('startFirst')}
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
                    <th className="ps-4">{t('project')}</th>
                    <th>{t('reviewLanguage')}</th>
                    <th>{t('risk')}</th>
                    <th>{t('issues')}</th>
                    <th>{t('compliance')}</th>
                    <th>{t('date')}</th>
                    <th></th>
                  </tr>
                </thead>

                <tbody>
                  {stats.recent_reviews.map((rev) => {
                    const riskColor = RISK_COLOR[rev.overall_risk] ?? 'secondary';

                    const date = rev.created_at
                      ? new Date(rev.created_at).toLocaleDateString(dateLocale, {
                          month: 'short',
                          day: 'numeric',
                          year: 'numeric',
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
                              {translateRisk(rev.overall_risk)}
                            </span>
                          ) : (
                            <span className="text-muted">—</span>
                          )}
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
                            {rev.compliance_status === 'Compliant'
                              ? t('compliant')
                              : rev.compliance_status || '—'}
                          </span>
                        </td>

                        <td className="text-secondary">{date}</td>

                        <td className="pe-4">
                          <Link
                            to="/review"
                            className="btn btn-outline-primary btn-sm py-0 px-2"
                            style={{ fontSize: '0.72rem' }}
                          >
                            {t('newReview')}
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
        <h6 className="fw-semibold text-dark mb-3">{t('quickActions')}</h6>

        <div className="d-flex gap-3 flex-wrap">
          <Link to="/review" className="btn btn-primary btn-sm px-4">
            <i className="bi bi-code-slash me-2"></i>
            {t('newReview')}
          </Link>

          <Link to="/history" className="btn btn-outline-secondary btn-sm px-4">
            <i className="bi bi-clock-history me-2"></i>
            {t('viewHistory')}
          </Link>
        </div>
      </div>
    </div>
  );
}
