import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource-variable/geist'
import '@fontsource-variable/geist-mono'
import './index.css'
import { App } from './App.tsx'

const rootEl = document.getElementById('root')!

// Preserve server-rendered SEO/GEO pages (/jobs/*, /roles/*, /companies/*) so React
// never wipes semantic HTML or clobbers canonical/robots/JobPosting head tags.
if (!rootEl.querySelector('[data-ssr-seo-page="true"]')) {
  createRoot(rootEl).render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
}
