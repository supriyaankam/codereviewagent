
import { Navigate } from 'react-router-dom';
import PropTypes from 'prop-types';
import { useAuth } from '../context/AuthContext';

export default function ProtectedRoute({ children, allowedRoles }) {
  const { currentUser, role, loading, firebaseReady } = useAuth();

  if (loading) {
    return (
      <div className="min-vh-100 d-flex align-items-center justify-content-center">
        <div className="spinner-border text-primary" role="status">
          <span className="visually-hidden">Loading...</span>
        </div>
      </div>
    );
  }

  // Preserve existing development mode.
  if (!firebaseReady) return children;

  if (!currentUser) {
    return <Navigate to="/login" replace />;
  }

  // Wait for a valid application role.
  if (!role) {
    return (
      <div className="container mt-5">
        <div className="alert alert-warning">
          Your account does not have an assigned application role.
          Please contact the administrator.
        </div>
      </div>
    );
  }

  // Check whether the user's role is permitted.
  if (allowedRoles && !allowedRoles.includes(role)) {
    return (
      <div className="container mt-5">
        <div className="alert alert-danger">
          <h5>Access Denied (403)</h5>
          You do not have permission to access this page.
        </div>
      </div>
    );
  }

  return children;
}

ProtectedRoute.propTypes = {
  children: PropTypes.node.isRequired,
  allowedRoles: PropTypes.arrayOf(
    PropTypes.oneOf(['developer', 'reviewer', 'admin'])
  ),
};

ProtectedRoute.defaultProps = {
  allowedRoles: null,
};
