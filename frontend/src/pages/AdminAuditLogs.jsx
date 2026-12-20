
import { useCallback, useEffect, useState } from 'react';
import { useAuth } from '../context/AuthContext';
import { getAuditLogs } from '../services/auditService';

export default function AdminAuditLogs() {
  const { currentUser } = useAuth();

  const [logs, setLogs] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  const loadLogs = useCallback(async () => {
    try {
      setLoading(true);
      setError('');

      const data = await getAuditLogs(currentUser);
      setLogs(Array.isArray(data) ? data : []);
    } catch (err) {
      setError(err.message || 'Unable to load audit logs.');
    } finally {
      setLoading(false);
    }
  }, [currentUser]);

  useEffect(() => {
    loadLogs();
  }, [loadLogs]);

  return (
    <div className="container-fluid p-4">
      <div className="d-flex justify-content-between align-items-center mb-4">
        <div>
          <h2>Security Audit Logs</h2>
          <p className="text-secondary mb-0">
            View recorded security and account activities.
          </p>
        </div>

        <button
          className="btn btn-primary"
          onClick={loadLogs}
          disabled={loading}
        >
          <i className="bi bi-arrow-clockwise me-2"></i>
          Refresh
        </button>
      </div>

      {error && (
        <div className="alert alert-danger" role="alert">
          {error}
        </div>
      )}

      {loading ? (
        <div className="text-center p-5">
          <div className="spinner-border text-primary" role="status"></div>
          <p className="mt-2">Loading audit logs...</p>
        </div>
      ) : (
        <div className="card shadow-sm">
          <div className="card-body">
            <div className="table-responsive">
              <table className="table table-hover align-middle">
                <thead>
                  <tr>
                    <th>User ID</th>
                    <th>Action</th>
                    <th>Endpoint</th>
                    <th>Timestamp</th>
                  </tr>
                </thead>

                <tbody>
                  {logs.length === 0 ? (
                    <tr>
                      <td colSpan="4" className="text-center py-4">
                        No audit logs found.
                      </td>
                    </tr>
                  ) : (
                    logs.map((log, index) => (
                      <tr key={log.id || index}>
                        <td className="text-break">{log.user_id || '-'}</td>
                        <td>{log.action || '-'}</td>
                        <td>{log.endpoint || '-'}</td>
                        <td>
                          {log.timestamp
                            ? new Date(log.timestamp).toLocaleString()
                            : '-'}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>

            <small className="text-secondary">
              Showing {logs.length} audit records.
            </small>
          </div>
        </div>
      )}
    </div>
  );
}
