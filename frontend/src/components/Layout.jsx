
import { NavLink, Outlet, useNavigate } from 'react-router-dom';
import { logoutUser } from '../services/authService';
import { useAuth } from '../context/AuthContext';
import CodeGuardLogo from './CodeGuardLogo';
import '../styles/Layout.css';

const navItems = [
  {
    to: '/dashboard',
    label: 'Dashboard',
    icon: 'bi-speedometer2',
    roles: ['developer', 'reviewer', 'admin'],
  },
  {
    to: '/review',
    label: 'Code Review',
    icon: 'bi-code-slash',
    roles: ['developer', 'admin'],
  },
  {
    to: '/autofix',
    label: 'Auto-Fix',
    icon: 'bi-magic',
    roles: ['developer', 'admin'],
  },
  {
    to: '/history',
    label: 'Review History',
    icon: 'bi-clock-history',
    roles: ['developer', 'reviewer', 'admin'],
  },
  {
    to: '/recently-deleted',
    label: 'Recently Deleted',
    icon: 'bi-trash3',
    roles: ['developer', 'admin'],
  },
  {
    to: '/project-history',
    label: 'Project History',
    icon: 'bi-folder2-open',
    roles: ['developer', 'admin'],
  },
  {
    to: '/standards',
    label: 'Team Standards',
    icon: 'bi-shield-check',
    roles: ['reviewer', 'admin'],
  },
  {
    to: '/bug-measurement',
    label: 'Bug Measurement',
    icon: 'bi-clipboard-data',
    roles: ['reviewer', 'admin'],
  },
  {
  to: '/audit-logs',
  label: 'Audit Logs',
  icon: 'bi-shield-lock',
  roles: ['admin'],
  },
];

export default function Layout() {
  const navigate = useNavigate();
  const { currentUser, role } = useAuth();

  async function handleLogout() {
    try {
      await logoutUser();
    } finally {
      navigate('/login', { replace: true });
    }
  }

  const visibleItems = navItems.filter(item =>
    item.roles.includes(role)
  );

  return (
    <div className="app-shell d-flex">
      <aside className="sidebar d-flex flex-column">

        <div className="sidebar-brand px-4 py-4">
          <span className="me-2 d-inline-flex">
            <CodeGuardLogo />
          </span>
          <span className="sidebar-brand-text">CodeGuard AI</span>
        </div>

        <nav className="flex-grow-1 px-3 mt-2">
          {visibleItems.map(({ to, label, icon }) => (
            <NavLink
              key={to}
              to={to}
              className={({ isActive }) =>
                `sidebar-link d-flex align-items-center gap-3 px-3 py-2 mb-1 rounded${isActive ? ' active' : ''}`
              }
            >
              <i className={`bi ${icon}`}></i>
              <span>{label}</span>
            </NavLink>
          ))}
        </nav>

        <div className="px-3 pb-4">
          {currentUser && (
            <div className="sidebar-user px-3 py-2 mb-2 rounded">
              <div className="d-flex align-items-center gap-2">
                <span className="sidebar-avatar d-flex align-items-center justify-content-center rounded-circle flex-shrink-0">
                  {(currentUser.displayName?.[0] ?? currentUser.email?.[0] ?? 'U').toUpperCase()}
                </span>

                <div className="overflow-hidden">
                  <div className="small fw-medium text-truncate" style={{ color: '#f1f5f9' }}>
                    {currentUser.displayName ?? currentUser.email ?? 'User'}
                  </div>
                  <small className="text-secondary text-capitalize">
                    {role ?? 'No role'}
                  </small>
                </div>
              </div>
            </div>
          )}

          <button
            onClick={handleLogout}
            className="sidebar-link sidebar-logout d-flex align-items-center gap-3 px-3 py-2 rounded w-100 border-0 bg-transparent"
          >
            <i className="bi bi-box-arrow-left"></i>
            <span>Logout</span>
          </button>
        </div>
      </aside>

      <main className="main-content flex-grow-1 overflow-auto">
        <Outlet />
      </main>
    </div>
  );
}
