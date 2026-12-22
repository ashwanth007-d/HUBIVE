import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom'
import { useAuth } from './context/AuthContext'
import Login from './pages/Login'
import LandingPage from './pages/LandingPage'
import DashboardLayout from './components/DashboardLayout'
import GeneratePage from './pages/GeneratePage'
import BillingPage from './pages/BillingPage'
import LibraryPage from './pages/LibraryPage'
import AdminDashboard from './pages/AdminDashboard'
import Particles from './components/Particles'
import PrivacyPage from './pages/PrivacyPage'
import TermsOfService from './pages/TermsOfService'

function PrivateRoute({ children }) {
  const { user, loading } = useAuth()
  if (loading) return <LoadingScreen />
  return user ? children : <Navigate to="/login" replace />
}

function AdminRoute({ children }) {
  const { user, isAdmin, loading } = useAuth()
  if (loading) return <LoadingScreen />
  if (!user) return <Navigate to="/login" replace />
  if (!isAdmin) return <Navigate to="/dashboard" replace />
  return children
}

function LoadingScreen() {
  return (
    <div className="min-h-screen bg-[#050505] flex items-center justify-center">
      <div className="w-10 h-10 rounded-full border-b-2 border-purple-500 animate-spin" />
    </div>
  )
}

function Root() {
  const { user, isAdmin, loading } = useAuth()
  if (loading) return <LoadingScreen />
  if (!user) return <LandingPage />
  return <Navigate to={isAdmin ? '/admin' : '/dashboard'} replace />
}

function LoginGuard() {
  const { user, isAdmin, loading } = useAuth()
  if (loading) return <LoadingScreen />
  if (user) return <Navigate to={isAdmin ? '/admin' : '/dashboard'} replace />
  return <Login />
}

export default function App() {
  return (
    <BrowserRouter>
      <div className="bg-transparent min-h-screen w-full relative overflow-x-hidden">
        <Particles />
        <Routes>
          <Route path="/" element={<Root />} />
          <Route path="/faceless-youtube-channel" element={<Root />} />
          <Route path="/automated-video-generation" element={<Root />} />
          <Route path="/youtube-shorts-generator" element={<Root />} />
          <Route path="/content-automation" element={<Root />} />
          <Route path="/faceless-video-generator" element={<Root />} />
          <Route path="/youtube-automation" element={<Root />} />
          <Route path="/cash-cow-youtube-channel" element={<Root />} />
          <Route path="/viral-shorts-generator" element={<Root />} />
          <Route path="/tiktok-automation" element={<Root />} />
          <Route path="/instagram-reels-generator" element={<Root />} />
          <Route path="/automated-shorts-creation" element={<Root />} />
          <Route path="/faceless-channel-ideas" element={<Root />} />
          <Route path="/youtube-automation-tools" element={<Root />} />
          <Route path="/short-form-content-generator" element={<Root />} />
          <Route path="/reddit-stories-to-video" element={<Root />} />
          <Route path="/creepy-stories-generator" element={<Root />} />
          <Route path="/finance-shorts-generator" element={<Root />} />
          <Route path="/health-shorts-generator" element={<Root />} />
          <Route path="/bulk-shorts-generator" element={<Root />} />
          <Route path="/youtube-shorts-automation" element={<Root />} />
          <Route path="/faceless-content-creation" element={<Root />} />
          <Route path="/automated-faceless-videos" element={<Root />} />
          <Route path="/youtube-cash-cow-automation" element={<Root />} />
          <Route path="/social-media-video-automation" element={<Root />} />
                    <Route path="/true-crime-shorts-generator" element={<Root />} />
          <Route path="/history-video-generator" element={<Root />} />
          <Route path="/motivational-shorts-generator" element={<Root />} />
          <Route path="/stoicism-content-generator" element={<Root />} />
          <Route path="/unsolved-mysteries-generator" element={<Root />} />
          <Route path="/science-facts-shorts" element={<Root />} />
          <Route path="/space-exploration-videos" element={<Root />} />
          <Route path="/business-shorts-generator" element={<Root />} />
          <Route path="/side-hustle-video-generator" element={<Root />} />
          <Route path="/real-estate-shorts-generator" element={<Root />} />
          <Route path="/psychology-shorts-generator" element={<Root />} />
          <Route path="/facts-top-10-generator" element={<Root />} />
          <Route path="/sleep-stories-generator" element={<Root />} />
          <Route path="/animal-facts-shorts" element={<Root />} />
          <Route path="/documentary-style-videos" element={<Root />} />
          <Route path="/long-form-video-automation" element={<Root />} />
          <Route path="/youtube-long-form-generator" element={<Root />} />
          <Route path="/multi-platform-video-distribution" element={<Root />} />
          <Route path="/bulk-video-creation" element={<Root />} />
          <Route path="/content-calendar-automation" element={<Root />} />
          <Route path="/evergreen-content-generator" element={<Root />} />
          <Route path="/series-video-generator" element={<Root />} />
          <Route path="/passive-income-youtube" element={<Root />} />
          <Route path="/faceless-channel-monetization" element={<Root />} />
          <Route path="/shorts-to-long-form-converter" element={<Root />} />
          <Route path="/reddit-horror-stories" element={<Root />} />
          <Route path="/scary-stories-to-video" element={<Root />} />
          <Route path="/mystery-stories-generator" element={<Root />} />
          <Route path="/relationship-advice-shorts" element={<Root />} />
          <Route path="/fitness-shorts-generator" element={<Root />} />
          <Route path="/nutrition-shorts-generator" element={<Root />} />
          <Route path="/login" element={<LoginGuard />} />
          <Route path="/privacy-policy" element={<PrivacyPage />} />
          <Route path="/terms-of-service" element={<TermsOfService />} />
          <Route
            path="/dashboard"
            element={<PrivateRoute><DashboardLayout /></PrivateRoute>}
          >
            <Route index element={<Navigate to="generate" replace />} />
            <Route path="generate" element={<GeneratePage />} />
            <Route path="history" element={<LibraryPage />} />
            <Route path="billing" element={<BillingPage />} />
          </Route>
          <Route path="/admin" element={<AdminRoute><AdminDashboard /></AdminRoute>} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </div>
    </BrowserRouter>
  )
}
