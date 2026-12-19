import { apiUrl } from './api.js';

export async function fetchDashboard(currentUser) {
  if (!currentUser) throw new Error('Sign in to load your dashboard.');

  const token = await currentUser.getIdToken();
  const response = await fetch(
    apiUrl(`/api/dashboard?user_id=${encodeURIComponent(currentUser.uid)}`),
    { headers: { Authorization: `Bearer ${token}` } },
  );
  const data = await response.json().catch(() => ({}));

  if (!response.ok) {
    throw new Error(data.detail || `Could not load dashboard (HTTP ${response.status}).`);
  }
  return data;
}

export async function fetchRepositoryDashboard(currentUser, repositoryId = '') {
  if (!currentUser) throw new Error('Sign in to load repository statistics.');

  const token = await currentUser.getIdToken();
  const query = repositoryId
    ? `?repository_id=${encodeURIComponent(repositoryId)}`
    : '';
  const response = await fetch(
    apiUrl(`/api/dashboard/repository-stats${query}`),
    { headers: { Authorization: `Bearer ${token}` } },
  );
  const data = await response.json().catch(() => ({}));

  if (!response.ok) {
    throw new Error(data.detail || `Could not load repository statistics (HTTP ${response.status}).`);
  }
  return data;
}

export async function linkDashboardRepository(currentUser, fullName) {
  if (!currentUser) throw new Error('Sign in to link a GitHub repository.');
  if (!fullName?.trim()) throw new Error('Enter a repository in owner/repository format.');

  const token = await currentUser.getIdToken();
  const response = await fetch(apiUrl('/api/dashboard/repositories'), {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${token}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ full_name: fullName.trim() }),
  });
  const data = await response.json().catch(() => ({}));

  if (!response.ok) {
    throw new Error(data.detail || `Could not link repository (HTTP ${response.status}).`);
  }
  return data.repository;
}
