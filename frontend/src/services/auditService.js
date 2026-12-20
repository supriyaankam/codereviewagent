
import { apiUrl } from './api.js';

export async function getAuditLogs(currentUser, limit = 100) {
  if (!currentUser) {
    throw new Error('Sign in to access audit logs.');
  }

  const token = await currentUser.getIdToken();

  const response = await fetch(
    apiUrl(`/api/audit-logs?limit=${limit}`),
    {
      method: 'GET',
      headers: {
        Authorization: `Bearer ${token}`,
      },
    }
  );

  const data = await response.json().catch(() => ({}));

  if (!response.ok) {
    const error = new Error(
      data.detail || `Failed to load audit logs (HTTP ${response.status}).`
    );
    error.status = response.status;
    throw error;
  }

  return data;
}
