import React, { useEffect, useRef } from 'react';

interface EyeTrackerProps {
  className?: string;
}

export const EyeTracker: React.FC<EyeTrackerProps> = ({ className = '' }) => {
  const leftPupilRef = useRef<HTMLSpanElement>(null);
  const rightPupilRef = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    const reducedMotion =
      typeof window !== 'undefined' &&
      Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
    if (reducedMotion) return;

    const handleMove = (e: PointerEvent) => {
      for (const pupil of [leftPupilRef.current, rightPupilRef.current]) {
        if (!pupil || !pupil.parentElement) continue;
        const rect = pupil.parentElement.getBoundingClientRect();
        const cx = rect.left + rect.width / 2;
        const cy = rect.top + rect.height / 2;
        const angle = Math.atan2(e.clientY - cy, e.clientX - cx);
        const dist = Math.min(4.5, Math.hypot(e.clientX - cx, e.clientY - cy) / 32);
        pupil.style.transform = `translate(${Math.cos(angle) * dist}px, ${Math.sin(angle) * dist}px)`;
      }
    };

    window.addEventListener('pointermove', handleMove, { passive: true });
    return () => window.removeEventListener('pointermove', handleMove);
  }, []);

  return (
    <span
      aria-hidden="true"
      className={`inline-flex items-center gap-1.5 select-none ${className}`}
    >
      <span className="size-7 rounded-full border border-[var(--border-strong)] bg-[var(--surface-subtle)] flex items-center justify-center overflow-hidden">
        <span
          ref={leftPupilRef}
          className="size-2.5 rounded-full bg-[var(--ink)] dark:bg-[var(--neon)] transition-transform duration-75 ease-linear will-change-transform"
        />
      </span>
      <span className="size-7 rounded-full border border-[var(--border-strong)] bg-[var(--surface-subtle)] flex items-center justify-center overflow-hidden">
        <span
          ref={rightPupilRef}
          className="size-2.5 rounded-full bg-[var(--ink)] dark:bg-[var(--neon)] transition-transform duration-75 ease-linear will-change-transform"
        />
      </span>
    </span>
  );
};
