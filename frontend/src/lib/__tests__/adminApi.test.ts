import { describe, expect, it } from 'vitest';
import {
  fetchAdminCoreData,
  getAutoDiscoveryNotice,
  getSourceHealthLabel,
} from '../../components/admin/adminApi';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('fetchAdminCoreData error surfacing', () => {
  it('surfaces a clear error message when all admin endpoints return 500', async () => {
    const mockFetch: typeof fetch = async () =>
      jsonResponse(
        {
          detail: 'Something went wrong on our side. Please try again in a moment.',
          code: 'INTERNAL_ERROR',
        },
        500
      );

    const res = await fetchAdminCoreData(mockFetch);
    expect(res.unauthorized).toBe(false);
    expect(res.failedEndpoints.length).toBe(8);
    expect(res.errorMessage).toBeTruthy();
    expect(res.errorMessage).toContain('500');
  });

  it('flags unauthorized when any admin endpoint returns 401', async () => {
    const mockFetch: typeof fetch = async () => jsonResponse({ detail: 'Not authenticated' }, 401);
    const res = await fetchAdminCoreData(mockFetch);
    expect(res.unauthorized).toBe(true);
  });

  it('preserves working sections while reporting partial 503 failures', async () => {
    const mockFetch: typeof fetch = async (input) => {
      const url = String(input);
      if (url.includes('/health-summary') || url.includes('/jobs')) {
        return jsonResponse({ detail: 'Database unavailable' }, 503);
      }
      if (url.includes('/companies')) return jsonResponse({ companies: [] });
      if (url.includes('/reports')) return jsonResponse({ reports: [] });
      if (url.includes('/config')) return jsonResponse({ gemini_free_tier_mode: true });
      if (url.includes('/boards')) return jsonResponse({ boards: [], total_count: 0 });
      if (url.includes('/fx-rates')) return jsonResponse({ rates: [] });
      return jsonResponse({ entries: [] });
    };

    const res = await fetchAdminCoreData(mockFetch);
    expect(res.unauthorized).toBe(false);
    expect(res.failedEndpoints).toEqual(['health-summary', 'jobs']);
    expect(res.errorMessage).toContain('503');
    expect(res.companies).toEqual([]);
    expect(res.boards).toEqual([]);
  });

  it('distinguishes pending first poll from real 0-job alarms', () => {
    expect(
      getSourceHealthLabel({ count: 0, isAlarm: false, trackedBoards: 1, polledBoards: 0 })
    ).toBe('Pending first poll');
    expect(
      getSourceHealthLabel({ count: 0, isAlarm: true, trackedBoards: 1, polledBoards: 1 })
    ).toBe('0-job alarm');
    expect(
      getSourceHealthLabel({ count: 12, isAlarm: false, trackedBoards: 2, polledBoards: 2 })
    ).toBe('Healthy');
    expect(
      getSourceHealthLabel({ count: 0, isAlarm: false, trackedBoards: 0, polledBoards: 0 })
    ).toBe('No boards');
  });

  it('returns null when auto-discovery is active and a clear notice when paused', () => {
    expect(
      getAutoDiscoveryNotice({
        auto_discovery_paused: false,
        auto_discovery_pause_reason: null,
      })
    ).toBeNull();

    const notice = getAutoDiscoveryNotice({
      auto_discovery_paused: true,
      auto_discovery_pause_reason: 'Tracked boards reached 120/120 cap.',
    });
    expect(notice).toBeTruthy();
    expect(notice).toContain('120/120');
  });
});
