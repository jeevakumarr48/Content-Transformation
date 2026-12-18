import { lazy, Suspense } from 'react'
import { Toaster } from 'react-hot-toast'
import { BrowserRouter, Navigate, Route, Routes } from 'react-router-dom'
import Layout from './components/Layout'
import { Spinner } from './components/ui'
import { AppProvider } from './lib/appContext'
import Dashboard from './pages/Dashboard'
import HistoryPage from './pages/History'
import NotFound from './pages/NotFound'
import Results from './pages/Results'
import SettingsPage from './pages/Settings'
import Workspace from './pages/Workspace'

const LegacyStudio = lazy(() => import('./legacy/LegacyStudio'))

export default function App() {
  return (
    <AppProvider>
      <BrowserRouter>
        <Routes>
          <Route element={<Layout />}>
            <Route index element={<Navigate to="/workspace" replace />} />
            <Route path="dashboard" element={<Dashboard />} />
            <Route path="workspace" element={<Workspace />} />
            <Route path="results/:id" element={<Results />} />
            <Route path="history" element={<HistoryPage />} />
            <Route path="settings" element={<SettingsPage />} />
            <Route path="*" element={<NotFound />} />
          </Route>
          <Route path="legacy" element={<Suspense fallback={<div className="p-8"><Spinner /></div>}><LegacyStudio /></Suspense>} />
        </Routes>
      </BrowserRouter>
      <Toaster position="bottom-right" toastOptions={{
        style: { background: 'var(--surface)', color: 'var(--ink)', border: '1px solid var(--line)', fontSize: '14px' },
      }} />
    </AppProvider>
  )
}
