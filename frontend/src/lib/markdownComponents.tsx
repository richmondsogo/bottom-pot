import React from 'react';
import type { Components } from 'react-markdown';
import { toSafeExternalUrl } from './normalize';

const renderMarkdownHeading = ({ children }: { children?: React.ReactNode }) => (
  <h4 className="font-semibold text-[15.5px] tracking-[-0.016em] text-[var(--ink)] mt-7 mb-2 first:mt-0">
    {children}
  </h4>
);

export const markdownComponents: Components = {
  h1: renderMarkdownHeading,
  h2: renderMarkdownHeading,
  h3: renderMarkdownHeading,
  h4: renderMarkdownHeading,
  p: ({ children }) => (
    <p className="text-[15.5px] text-[var(--ink-muted)] leading-[1.72] mb-3.5 last:mb-0 [text-wrap:pretty]">
      {children}
    </p>
  ),
  ul: ({ children }) => (
    <ul className="list-disc pl-5 mb-4 space-y-2 text-[15.5px] text-[var(--ink-muted)] leading-[1.68]">
      {children}
    </ul>
  ),
  ol: ({ children }) => (
    <ol className="list-decimal pl-5 mb-4 space-y-2 text-[15.5px] text-[var(--ink-muted)] leading-[1.68]">
      {children}
    </ol>
  ),
  li: ({ children }) => (
    <li className="pl-0.5 text-[var(--ink-muted)] leading-[1.68]">{children}</li>
  ),
  strong: ({ children }) => (
    <strong className="font-semibold text-[var(--ink)]">{children}</strong>
  ),
  em: ({ children }) => <em className="italic text-[var(--ink-muted)]">{children}</em>,
  a: ({ href, children }) => {
    const safeHref = toSafeExternalUrl(href, { allowMailto: true });
    if (!safeHref) {
      return <span className="text-[var(--ink-muted)]">{children}</span>;
    }
    return (
      <a
        href={safeHref}
        target="_blank"
        rel="noopener noreferrer"
        className="underline text-[var(--ink)] hover:text-[var(--ink-muted)]"
      >
        {children}
      </a>
    );
  },
  hr: () => <hr className="my-3 border-[var(--border-subtle)]" />,
};
