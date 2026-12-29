import type { NormalizedJob } from '../types';
import { toSafeExternalUrl } from './normalize';

const AGGREGATOR_HOSTS = ['myjobmag.com', 'hotnigerianjobs.com'] as const;
const IGNORED_EMAIL_DOMAINS = [
  'myjobmag.com',
  'hotnigerianjobs.com',
  'example.com',
  'example.org',
] as const;

const APPLY_SECTION_RE =
  /(?:^|\n)\s*(?:#{1,4}\s*)?(?:\*{1,2})?(?:method\s+of\s+application|how\s+to\s+apply)(?:\*{1,2})?\s*:?\s*(?:\n|$)/i;
const EMAIL_RE = /[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}/g;

export type ApplyAction =
  | { kind: 'email'; email: string; mailtoHref: string; label: 'Apply by email' }
  | { kind: 'direct'; url: string; label: 'Open employer listing' }
  | { kind: 'fallback'; url: string; label: 'Open listing' };

export function isAggregatorApplyUrl(rawUrl?: string | null): boolean {
  if (!rawUrl) return false;
  try {
    const parsed = new URL(rawUrl);
    const host = parsed.hostname.toLowerCase().replace(/\.$/, '');
    return AGGREGATOR_HOSTS.some((d) => host === d || host.endsWith(`.${d}`));
  } catch {
    return false;
  }
}

export function extractApplicationEmail(description?: string | null): string | null {
  if (!description) return null;
  const match = APPLY_SECTION_RE.exec(description);
  if (!match) return null;
  let section = description.slice(match.index + match[0].length);
  const nextHeadingIdx = section.search(/\n#{1,4}\s+/);
  if (nextHeadingIdx >= 0) {
    section = section.slice(0, nextHeadingIdx);
  }
  const matches = section.match(EMAIL_RE) || [];
  for (const raw of matches) {
    const addr = raw.trim().replace(/[.,;:]+$/, '');
    const atIdx = addr.lastIndexOf('@');
    if (atIdx < 0) continue;
    const domain = addr.slice(atIdx + 1).toLowerCase();
    if (IGNORED_EMAIL_DOMAINS.some((d) => domain === d || domain.endsWith(`.${d}`))) {
      continue;
    }
    return addr;
  }
  return null;
}

export function buildApplyAction(
  job: Pick<NormalizedJob, 'apply_url' | 'source_url' | 'title' | 'displayTitle' | 'description'>,
  resolvedDescription?: string | null
): ApplyAction {
  const rawUrl = job.apply_url || job.source_url || '';
  const safeUrl = toSafeExternalUrl(rawUrl, { allowMailto: true }) || '';
  const aggregator = isAggregatorApplyUrl(safeUrl);

  if (aggregator) {
    const email = extractApplicationEmail(resolvedDescription ?? job.description);
    if (email) {
      const subjectTitle = (job.displayTitle || job.title || 'Job Application').trim();
      const mailtoHref = `mailto:${email}?subject=${encodeURIComponent(`Application for ${subjectTitle}`)}`;
      return {
        kind: 'email',
        email,
        mailtoHref,
        label: 'Apply by email',
      };
    }
    return {
      kind: 'fallback',
      url: safeUrl,
      label: 'Open listing',
    };
  }

  return {
    kind: 'direct',
    url: safeUrl,
    label: 'Open employer listing',
  };
}
