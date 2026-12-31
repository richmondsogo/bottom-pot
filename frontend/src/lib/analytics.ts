import { apiUrl } from './apiBase';
import { isMockModeActive } from './mock';

export interface AnalyticsCheckContext {
  isProd?: boolean;
  isMock?: boolean;
  isWebdriver?: boolean;
  pathname?: string;
}

export type ProductAnalyticsEvent =
  | 'page_view'
  | 'search_submitted'
  | 'search_zero_results'
  | 'job_opened'
  | 'apply_clicked'
  | 'country_selected'
  | 'job_saved'
  | 'listing_shared';

export function shouldEnableVercelAnalytics(ctx?: AnalyticsCheckContext): boolean {
  const isProd =
    ctx?.isProd !== undefined
      ? ctx.isProd
      : typeof import.meta !== 'undefined' && Boolean(import.meta.env?.PROD);
  if (!isProd) return false;

  const mockActive = ctx?.isMock !== undefined ? ctx.isMock : isMockModeActive();
  if (mockActive) return false;

  const isWebdriver =
    ctx?.isWebdriver !== undefined
      ? ctx.isWebdriver
      : typeof navigator !== 'undefined' && Boolean(navigator.webdriver);
  if (isWebdriver) return false;

  if (ctx?.pathname === undefined && typeof window === 'undefined') {
    return false;
  }

  const pathname = ctx?.pathname !== undefined ? ctx.pathname : window.location.pathname;
  const cleanPath = (pathname || '/').replace(/\/+$/, '') || '/';
  if (cleanPath === '/admin') return false;

  return true;
}

export function extractReferrerHost(rawReferrer?: string, currentHost?: string): string {
  const value = (rawReferrer ?? '').trim();
  if (!value) return 'direct';
  try {
    const url = new URL(value.includes('://') ? value : `https://${value}`);
    const host = url.hostname.toLowerCase().replace(/^www\./, '');
    const own = (currentHost ?? '').toLowerCase().replace(/^www\./, '');
    if (!host || (own && host === own) || host === 'localhost' || host === '127.0.0.1') {
      return 'direct';
    }
    return host.slice(0, 64);
  } catch {
    return 'direct';
  }
}

export function detectDeviceKind(): 'mobile' | 'tablet' | 'desktop' {
  if (typeof window === 'undefined') return 'desktop';
  const width = window.innerWidth || 1280;
  if (width < 768) return 'mobile';
  if (width < 1024) return 'tablet';
  return 'desktop';
}

export function trackProductEvent(
  event: ProductAnalyticsEvent,
  dimensions?: Record<string, string | undefined>,
  ctx?: AnalyticsCheckContext
): void {
  if (!shouldEnableVercelAnalytics(ctx)) return;
  try {
    const cleanDims: Record<string, string> = {};
    if (dimensions) {
      for (const [key, val] of Object.entries(dimensions)) {
        if (typeof val === 'string' && val.trim()) {
          cleanDims[key] = val.trim().slice(0, 80);
        }
      }
    }
    const body = JSON.stringify({ event, dimensions: cleanDims });
    const endpoint = apiUrl('/api/analytics/event');
    if (typeof navigator !== 'undefined' && typeof navigator.sendBeacon === 'function') {
      const blob = new Blob([body], { type: 'application/json' });
      if (navigator.sendBeacon(endpoint, blob)) return;
    }
    if (typeof fetch === 'function') {
      void fetch(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body,
        keepalive: true,
        credentials: 'omit',
      }).catch(() => {});
    }
  } catch {
    // Analytics must never interrupt user flows
  }
}
