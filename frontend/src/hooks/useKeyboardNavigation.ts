import { useEffect, type RefObject } from 'react';
import type { NormalizedJob } from '../types';
import type { AppRoute } from '../lib/router';

interface UseKeyboardNavigationOptions {
  route: AppRoute;
  screen: 'form' | 'loading' | 'delivery' | 'error';
  sortedResults: NormalizedJob[];
  activeRowIndex: number;
  setActiveRowIndex: (index: number) => void;
  selectedJob: NormalizedJob | null;
  setSelectedJob: React.Dispatch<React.SetStateAction<NormalizedJob | null>>;
  commandOpen: boolean;
  setCommandOpen: (open: boolean) => void;
  shortcutsOpen: boolean;
  setShortcutsOpen: React.Dispatch<React.SetStateAction<boolean>>;
  setEasterEggOpen: (open: boolean) => void;
  searchInputRef: RefObject<HTMLInputElement | null>;
  onToggleSave: (job: NormalizedJob) => void;
}

export function useKeyboardNavigation({
  route,
  screen,
  sortedResults,
  activeRowIndex,
  setActiveRowIndex,
  selectedJob,
  setSelectedJob,
  commandOpen,
  setCommandOpen,
  shortcutsOpen,
  setShortcutsOpen,
  setEasterEggOpen,
  searchInputRef,
  onToggleSave,
}: UseKeyboardNavigationOptions) {
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      const target = document.activeElement;
      const isInput =
        target instanceof HTMLInputElement ||
        target instanceof HTMLTextAreaElement ||
        target instanceof HTMLSelectElement ||
        target?.getAttribute('contenteditable') === 'true';

      if (e.key === 'Escape') {
        if (commandOpen) {
          setCommandOpen(false);
          return;
        }
        if (shortcutsOpen) {
          setShortcutsOpen(false);
          return;
        }
        if (selectedJob) {
          setSelectedJob(null);
          return;
        }
      }

      if (isInput || e.metaKey || e.ctrlKey || e.altKey) return;

      if (e.key === '/') {
        e.preventDefault();
        searchInputRef.current?.focus();
        return;
      }

      if (e.key === '?') {
        e.preventDefault();
        setShortcutsOpen((prev) => !prev);
        return;
      }

      if (screen === 'delivery' && sortedResults.length > 0) {
        if (e.key === 'j' || e.key === 'ArrowDown') {
          e.preventDefault();
          const nextIdx = Math.min(sortedResults.length - 1, activeRowIndex + 1);
          setActiveRowIndex(nextIdx);
          if (window.innerWidth >= 1024 && sortedResults[nextIdx]) {
            setSelectedJob(sortedResults[nextIdx]);
          }
        } else if (e.key === 'k' || e.key === 'ArrowUp') {
          e.preventDefault();
          const nextIdx = Math.max(0, activeRowIndex - 1);
          setActiveRowIndex(nextIdx);
          if (window.innerWidth >= 1024 && sortedResults[nextIdx]) {
            setSelectedJob(sortedResults[nextIdx]);
          }
        } else if (e.key === 'Enter' || e.key === 'o') {
          if (activeRowIndex >= 0 && activeRowIndex < sortedResults.length) {
            e.preventDefault();
            const targetJob = sortedResults[activeRowIndex];
            setSelectedJob((prev) => (prev?.id === targetJob.id ? null : targetJob));
          }
        } else if (e.key === 's' || e.key === 'S') {
          const targetJob =
            selectedJob ||
            (activeRowIndex >= 0 && activeRowIndex < sortedResults.length
              ? sortedResults[activeRowIndex]
              : null);
          if (targetJob) {
            e.preventDefault();
            onToggleSave(targetJob);
          }
        }
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [
    screen,
    sortedResults,
    activeRowIndex,
    selectedJob,
    shortcutsOpen,
    commandOpen,
    setActiveRowIndex,
    setSelectedJob,
    setCommandOpen,
    setShortcutsOpen,
    searchInputRef,
    onToggleSave,
  ]);

  useEffect(() => {
    if (route !== 'about') return;
    let typed = '';
    const onType = (e: KeyboardEvent) => {
      const target = document.activeElement;
      if (
        target instanceof HTMLInputElement ||
        target instanceof HTMLTextAreaElement ||
        target instanceof HTMLSelectElement ||
        target?.getAttribute('contenteditable') === 'true'
      ) {
        return;
      }
      if (e.metaKey || e.ctrlKey || e.altKey || e.key.length !== 1) return;
      typed = (typed + e.key.toLowerCase()).slice(-6);
      if (typed === 'jollof') {
        setEasterEggOpen(true);
        typed = '';
      }
    };
    window.addEventListener('keydown', onType);
    return () => window.removeEventListener('keydown', onType);
  }, [route, setEasterEggOpen]);
}
