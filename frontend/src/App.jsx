
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import 'bootstrap/dist/css/bootstrap.min.css';
import 'bootstrap-icons/font/bootstrap-icons.css';
import './App.css';

import { AuthProvider } from './context/AuthContext';
import ProtectedRoute from './components/ProtectedRoute';
import Layout from './components/Layout';

import Login from './pages/Login';
import Register from './pages/Register';
import Dashboard from './pages/Dashboard';
import CodeReview from './pages/CodeReview';
import AutoFix from './pages/AutoFix';
import ReviewHistory from './pages/ReviewHistory';
import RecentlyDeleted from './pages/RecentlyDeleted';
import ProjectHistory from './pages/ProjectHistory';
import TeamStandards from './pages/TeamStandards';
import BugMeasurement from './pages/BugMeasurement';
import AdminAuditLogs from './pages/AdminAuditLogs';

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="/register" element={<Register />} />

          <Route
            element={
              <ProtectedRoute>
                <Layout />
              </ProtectedRoute>
            }
          >
            <Route path="/dashboard" element={<Dashboard />} />

            <Route
              path="/review"
              element={
                <ProtectedRoute allowedRoles={['developer', 'admin']}>
                  <CodeReview />
                </ProtectedRoute>
              }
            />

            <Route
              path="/autofix"
              element={
                <ProtectedRoute allowedRoles={['developer', 'admin']}>
                  <AutoFix />
                </ProtectedRoute>
              }
            />

            <Route
              path="/history"
              element={
                <ProtectedRoute allowedRoles={['developer', 'reviewer', 'admin']}>
                  <ReviewHistory />
                </ProtectedRoute>
              }
            />

            <Route
              path="/recently-deleted"
              element={
                <ProtectedRoute allowedRoles={['developer', 'admin']}>
                  <RecentlyDeleted />
                </ProtectedRoute>
              }
            />

            <Route
              path="/project-history"
              element={
                <ProtectedRoute allowedRoles={['developer', 'admin']}>
                  <ProjectHistory />
                </ProtectedRoute>
              }
            />

            <Route
              path="/standards"
              element={
                <ProtectedRoute allowedRoles={['reviewer', 'admin']}>
                  <TeamStandards />
                </ProtectedRoute>
              }
            />

            <Route
              path="/bug-measurement"
              element={
                <ProtectedRoute allowedRoles={['reviewer', 'admin']}>
                  <BugMeasurement />
                </ProtectedRoute>
              }
            />

            <Route
              path="/audit-logs"
              element={
                <ProtectedRoute allowedRoles={['admin']}>
                  <AdminAuditLogs />
                </ProtectedRoute>
              }
            />
          </Route>

          <Route path="*" element={<Navigate to="/login" replace />} />
        </Routes>
      </BrowserRouter>
    </AuthProvider>
  );
}
