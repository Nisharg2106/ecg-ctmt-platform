import React from "react";
import ReactDOM from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Routes, Route } from "react-router-dom";
import "./styles/index.css";
import AppShell from "./components/AppShell";
import RequireAuth from "./components/RequireAuth";
import LoginPage from "./pages/LoginPage";
import UploadPage from "./pages/UploadPage";
import UploadDetailPage from "./pages/UploadDetailPage";
import ReviewQueuePage from "./pages/ReviewQueuePage";
import ReportReviewPage from "./pages/ReportReviewPage";
import ReportsHistoryPage from "./pages/ReportsHistoryPage";
import DashboardPage from "./pages/DashboardPage";
import AdminPage from "./pages/AdminPage";
import AuditLogPage from "./pages/AuditLogPage";
import EcgViewerPage from "./pages/EcgViewerPage";

const queryClient = new QueryClient();

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <Routes>
          <Route path="/login" element={<LoginPage />} />
          <Route element={<RequireAuth />}>
            <Route element={<AppShell />}>
              <Route path="/" element={<UploadPage />} />
              <Route path="/uploads/:uploadId" element={<UploadDetailPage />} />
              <Route path="/review-queue" element={<ReviewQueuePage />} />
              <Route path="/review/:draftReportId" element={<ReportReviewPage />} />
              <Route path="/reports" element={<ReportsHistoryPage />} />
              <Route path="/dashboard" element={<DashboardPage />} />
              <Route path="/admin" element={<AdminPage />} />
              <Route path="/audit-log" element={<AuditLogPage />} />
              <Route path="/ecg-viewer" element={<EcgViewerPage />} />
            </Route>
          </Route>
        </Routes>
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>
);
