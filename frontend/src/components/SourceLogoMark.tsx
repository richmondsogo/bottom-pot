import React, { useState } from 'react';
import { buildLogoDevUrl } from '../lib/logo';

interface SourceLogoMarkProps {
  id: string;
  name?: string;
  className?: string;
}

const SOURCE_DOMAINS: Record<string, string> = {
  greenhouse: 'greenhouse.io',
  lever: 'lever.co',
  ashby: 'ashbyhq.com',
  workable: 'workable.com',
  recruitee: 'recruitee.com',
  smartrecruiters: 'smartrecruiters.com',
  teamtailor: 'teamtailor.com',
  personio: 'personio.com',
  pinpointhq: 'pinpointhq.com',
  workday: 'workday.com',
  jobberman: 'jobberman.com',
  myjobmag: 'myjobmag.com',
  hotnigerianjobs: 'hotnigerianjobs.com',
};

const FallbackSvg: React.FC<{ id: string; className: string }> = ({ id, className }) => {
  switch (id) {
    case 'greenhouse':
      return (
        <svg viewBox="0 0 20 20" fill="none" className={className} aria-hidden="true">
          <path
            d="M10 3C6.1 3 3 6.1 3 10c0 2.5 1.3 4.8 3.3 6h7.4c2-1.2 3.3-3.5 3.3-6 0-3.9-3.1-7-7-7Z"
            stroke="currentColor"
            strokeWidth="1.6"
          />
          <path d="M10 7v6M7 10h6" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
        </svg>
      );
    case 'lever':
      return (
        <svg viewBox="0 0 20 20" fill="none" className={className} aria-hidden="true">
          <path d="M5 4v12h10" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
          <circle cx="13.5" cy="6.5" r="2.2" fill="currentColor" />
        </svg>
      );
    case 'ashby':
      return (
        <svg viewBox="0 0 20 20" fill="none" className={className} aria-hidden="true">
          <path d="M10 3L16.5 16H3.5L10 3Z" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
          <path d="M7.2 12.2h5.6" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
        </svg>
      );
    case 'workable':
      return (
        <svg viewBox="0 0 20 20" fill="none" className={className} aria-hidden="true">
          <path d="M3 6l3.2 8.5L10 7.5l3.8 7L17 6" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      );
    case 'recruitee':
      return (
        <svg viewBox="0 0 20 20" fill="none" className={className} aria-hidden="true">
          <circle cx="10" cy="10" r="6.5" stroke="currentColor" strokeWidth="1.6" />
          <circle cx="10" cy="10" r="2.2" fill="currentColor" />
        </svg>
      );
    case 'smartrecruiters':
      return (
        <svg viewBox="0 0 20 20" fill="none" className={className} aria-hidden="true">
          <rect x="3.5" y="3.5" width="13" height="13" rx="3.5" stroke="currentColor" strokeWidth="1.6" />
          <path d="M7 10.5l2 2 4-4.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      );
    case 'teamtailor':
      return (
        <svg viewBox="0 0 20 20" fill="none" className={className} aria-hidden="true">
          <path d="M4 5.5h12M10 5.5v10.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
        </svg>
      );
    case 'personio':
      return (
        <svg viewBox="0 0 20 20" fill="none" className={className} aria-hidden="true">
          <path d="M6 16V4h5.2a3.8 3.8 0 0 1 0 7.6H6" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      );
    case 'pinpointhq':
      return (
        <svg viewBox="0 0 20 20" fill="none" className={className} aria-hidden="true">
          <path d="M10 17s5.5-4.4 5.5-8.5a5.5 5.5 0 1 0-11 0C4.5 12.6 10 17 10 17Z" stroke="currentColor" strokeWidth="1.6" />
          <circle cx="10" cy="8.5" r="1.8" fill="currentColor" />
        </svg>
      );
    case 'workday':
      return (
        <svg viewBox="0 0 20 20" fill="none" className={className} aria-hidden="true">
          <path d="M3.5 13a6.5 6.5 0 0 1 13 0" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
          <path d="M6.5 13a3.5 3.5 0 0 1 7 0" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
        </svg>
      );
    case 'jobberman':
      return (
        <svg viewBox="0 0 20 20" fill="none" className={className} aria-hidden="true">
          <path d="M12.5 4v8.2a3.5 3.5 0 0 1-7 0" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
          <circle cx="12.5" cy="4" r="1.3" fill="currentColor" />
        </svg>
      );
    case 'myjobmag':
      return (
        <svg viewBox="0 0 20 20" fill="none" className={className} aria-hidden="true">
          <path d="M4 15V5l6 5.5L16 5v10" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      );
    case 'hotnigerianjobs':
      return (
        <svg viewBox="0 0 20 20" fill="none" className={className} aria-hidden="true">
          <path
            d="M10 3.5c2.2 2.4 4.5 4.8 4.5 7.8a4.5 4.5 0 1 1-9 0c0-1.9 1-3.6 2.2-5 .2 1.4 1.1 2.2 2.3 2.2.3-1.8.4-3.3 0-5Z"
            stroke="currentColor"
            strokeWidth="1.5"
            strokeLinejoin="round"
          />
        </svg>
      );
    default:
      return (
        <svg viewBox="0 0 20 20" fill="none" className={className} aria-hidden="true">
          <circle cx="10" cy="10" r="6" stroke="currentColor" strokeWidth="1.6" />
        </svg>
      );
  }
};

export const SourceLogoMark: React.FC<SourceLogoMarkProps> = ({
  id,
  name,
  className = 'size-5 shrink-0',
}) => {
  const [failedUrls, setFailedUrls] = useState<Record<string, boolean>>({});
  const domain = SOURCE_DOMAINS[id];

  const candidates: string[] = [];
  if (domain) {
    const logoDevUrl = buildLogoDevUrl(domain, undefined, 64);
    if (logoDevUrl) {
      candidates.push(logoDevUrl);
    }
    candidates.push(
      `https://www.google.com/s2/favicons?domain=${encodeURIComponent(domain)}&sz=64`
    );
  }

  const activeUrl = candidates.find((url) => !failedUrls[url]) ?? null;

  if (activeUrl) {
    return (
      <span
        data-testid="source-logo-mark"
        className={`${className} rounded-[5px] bg-white border border-[var(--border)] p-[2px] inline-flex items-center justify-center overflow-hidden`}
      >
        <img
          src={activeUrl}
          alt={name ? `${name} logo` : ''}
          aria-hidden={!name}
          width={24}
          height={24}
          loading="lazy"
          decoding="async"
          referrerPolicy="no-referrer"
          className="size-full object-contain rounded-[3px]"
          onError={() =>
            setFailedUrls((prev) => (prev[activeUrl] ? prev : { ...prev, [activeUrl]: true }))
          }
        />
      </span>
    );
  }

  return <FallbackSvg id={id} className={className} />;
};
