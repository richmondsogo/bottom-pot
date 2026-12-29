import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import '@fontsource-variable/geist'
import '@fontsource-variable/geist-mono'
import './index.css'
import { App } from './App.tsx'
import { JobSharePage, type SsrJobPayload } from './pages/JobSharePage.tsx'

const rootEl = document.getElementById('root')!

function readEmbeddedJobPayload(): SsrJobPayload | null {
  const el = document.getElementById('bp-ssr-job-data')
  if (!el || !el.textContent) return null
  try {
    const parsed = JSON.parse(el.textContent) as SsrJobPayload
    if (parsed && parsed.job && typeof parsed.job.id === 'string') {
      return parsed
    }
  } catch {
    return null
  }
  return null
}

// Mount interactive JobSharePage on /jobs/* while leaving all <head> OG/canonical/JSON-LD tags intact.
// Preserve static semantic HTML for hub SEO pages (/roles/*, /companies/*).
if (rootEl.querySelector('[data-ssr-job-page="true"]')) {
  const ssrJobData = readEmbeddedJobPayload()
  if (ssrJobData) {
    createRoot(rootEl).render(
      <StrictMode>
        <JobSharePage initialData={ssrJobData} />
      </StrictMode>,
    )
  }
} else if (!rootEl.querySelector('[data-ssr-seo-page="true"]')) {
  createRoot(rootEl).render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
}
