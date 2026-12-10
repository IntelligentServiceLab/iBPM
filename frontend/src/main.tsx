import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import AuthShell from './auth/AuthShell'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <AuthShell><App /></AuthShell>
  </StrictMode>,
)
