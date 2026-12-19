import type { ReactNode } from "react";
import { BrowserRouter, Navigate, Route, Routes } from "react-router-dom";

import { AuthProvider } from "./auth/AuthContext";
import { useAuth, type Role } from "./auth/context";
import Layout from "./components/Layout";
import ActivatePage from "./pages/ActivatePage";
import HospitalAdminDashboard from "./pages/hospital-admin/HospitalAdminDashboard";
import DoctorDashboard from "./pages/doctor/DoctorDashboard";
import LoginPage from "./pages/LoginPage";
import PatientDashboard from "./pages/patient/PatientDashboard";
import { RecoverPage } from "./pages/RecoverPage";
import RegisterPage, { VerifyEmailPage } from "./pages/RegisterPage";
import SecurityPage from "./pages/SecurityPage";
import SuperAdminDashboard from "./pages/super-admin/SuperAdminDashboard";

function RequireRole({ role, children }: { role: Role; children: ReactNode }) {
  const { me, loading } = useAuth();
  if (loading) {
    return <p>…</p>;
  }
  if (!me) {
    return <Navigate to="/login" replace />;
  }
  if (me.role !== role) {
    return <Navigate to="/" replace />;
  }
  return <>{children}</>;
}

function RequireAuth({ children }: { children: ReactNode }) {
  const { me, loading } = useAuth();
  if (loading) {
    return <p>…</p>;
  }
  if (!me) {
    return <Navigate to="/login" replace />;
  }
  return <>{children}</>;
}

function Home() {
  const { me, loading } = useAuth();
  if (loading) {
    return <p>…</p>;
  }
  if (!me) {
    return <Navigate to="/login" replace />;
  }
  if (me.role === "patient") {
    return <PatientDashboard />;
  }
  if (me.role === "doctor") {
    return <DoctorDashboard />;
  }
  if (me.role === "hospital_admin") {
    return <HospitalAdminDashboard />;
  }
  return <SuperAdminDashboard />;
}

export default function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Layout>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/register" element={<RegisterPage />} />
            <Route path="/verify-email" element={<VerifyEmailPage />} />
            <Route path="/recover" element={<RecoverPage />} />
            <Route path="/activate" element={<ActivatePage />} />
            <Route
              path="/security"
              element={
                <RequireAuth>
                  <SecurityPage />
                </RequireAuth>
              }
            />
            <Route
              path="/patient"
              element={
                <RequireRole role="patient">
                  <PatientDashboard />
                </RequireRole>
              }
            />
            <Route
              path="/doctor"
              element={
                <RequireRole role="doctor">
                  <DoctorDashboard />
                </RequireRole>
              }
            />
            <Route
              path="/hospital-admin"
              element={
                <RequireRole role="hospital_admin">
                  <HospitalAdminDashboard />
                </RequireRole>
              }
            />
            <Route
              path="/super-admin"
              element={
                <RequireRole role="super_admin">
                  <SuperAdminDashboard />
                </RequireRole>
              }
            />
            <Route path="/" element={<Home />} />
            <Route path="*" element={<Navigate to="/" replace />} />
          </Routes>
        </Layout>
      </BrowserRouter>
    </AuthProvider>
  );
}
