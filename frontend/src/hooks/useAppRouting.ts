import { useEffect, useRef, useState } from 'react';
import { verifyAdminSession, logoutAdmin } from '../lib/adminAuth';
import { applyRouteMetadata } from '../lib/applyRouteMetadata';
import { resolveRoute, routeToPath, type AppRoute } from '../lib/router';
import { runViewTransition } from '../lib/viewTransition';

export type AdminAuthState = 'checking' | 'anonymous' | 'authenticated';

const SEARCH_URL_KEYS = [
  'view',
  'q',
  'loc',
  'wm',
  'age',
  'ng',
  'cc',
  'elig',
  'cat',
  'flt',
  'prov',
  'rem',
  'emp',
  'sal',
  'saved',
] as const;

export function useAppRouting() {
  const [isAdminRoute, setIsAdminRoute] = useState<boolean>(
    () => typeof window !== 'undefined' && window.location.pathname === '/admin'
  );
  const [adminAuth, setAdminAuth] = useState<AdminAuthState>(() =>
    typeof window !== 'undefined' && window.location.pathname === '/admin' ? 'checking' : 'anonymous'
  );
  const [adminView, setAdminView] = useState<'dashboard' | 'workspace'>(() => {
    if (typeof window !== 'undefined') {
      const sp = new URLSearchParams(window.location.search);
      if (sp.has('q') || sp.has('mock')) return 'workspace';
    }
    return 'dashboard';
  });
  const autoSearchDecidedRef = useRef(false);
  const [urlChangeNonce, setUrlChangeNonce] = useState(0);

  const [theme, setTheme] = useState<'light' | 'dark'>(() => {
    if (typeof window !== 'undefined') {
      const saved = localStorage.getItem('bp.theme');
      if (saved === 'light' || saved === 'dark') return saved;
      if (window.matchMedia('(prefers-color-scheme: dark)').matches) return 'dark';
    }
    return 'light';
  });

  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark');
  }, [theme]);

  const handleToggleTheme = () => {
    setTheme((prev) => {
      const next = prev === 'light' ? 'dark' : 'light';
      localStorage.setItem('bp.theme', next);
      document.documentElement.classList.toggle('dark', next === 'dark');
      return next;
    });
  };

  const [route, setRoute] = useState<AppRoute>(() =>
    typeof window !== 'undefined'
      ? resolveRoute(window.location.pathname, window.location.search)
      : 'home'
  );
  const isWorkspaceRoute = route === 'search' || route === 'admin';

  useEffect(() => {
    applyRouteMetadata(route);
  }, [route]);

  const navigateTo = (targetRoute: AppRoute, updateUrl = true) => {
    const applyRoute = () => {
      setRoute(targetRoute);
      if (updateUrl && typeof window !== 'undefined') {
        const url = new URL(window.location.href);
        if (targetRoute === 'search') {
          if (url.pathname !== '/app' && url.pathname !== '/admin') {
            url.pathname = '/app';
          }
          url.searchParams.delete('view');
        } else if (targetRoute === 'admin') {
          url.pathname = '/admin';
          url.searchParams.delete('view');
        } else {
          url.pathname = routeToPath(targetRoute);
          for (const key of SEARCH_URL_KEYS) {
            url.searchParams.delete(key);
          }
        }
        setIsAdminRoute(url.pathname === '/admin');
        autoSearchDecidedRef.current = false;
        window.history.pushState({ route: targetRoute }, '', url.toString());
        window.scrollTo({ top: 0, behavior: 'auto' });
      }
    };
    runViewTransition(applyRoute);
  };

  const pushAppPath = (clearSearchParams = false) => {
    if (typeof window === 'undefined') return;
    const url = new URL(window.location.href);
    url.pathname = '/app';
    if (clearSearchParams) {
      for (const key of SEARCH_URL_KEYS) {
        url.searchParams.delete(key);
      }
    } else {
      url.searchParams.delete('view');
    }
    setIsAdminRoute(false);
    autoSearchDecidedRef.current = true;
    window.history.pushState({ route: 'search' }, '', url.toString());
    window.scrollTo({ top: 0, behavior: 'auto' });
  };

  useEffect(() => {
    const handlePopState = () => {
      setIsAdminRoute(window.location.pathname === '/admin');
      autoSearchDecidedRef.current = false;
      setRoute(resolveRoute(window.location.pathname, window.location.search));
      setUrlChangeNonce((n) => n + 1);
    };
    window.addEventListener('popstate', handlePopState);
    return () => window.removeEventListener('popstate', handlePopState);
  }, []);

  useEffect(() => {
    if (!isAdminRoute) return;
    setAdminAuth('checking');
    let active = true;
    verifyAdminSession().then((isAuthed) => {
      if (active) setAdminAuth(isAuthed ? 'authenticated' : 'anonymous');
    });
    return () => {
      active = false;
    };
  }, [isAdminRoute]);

  const handleLogout = async () => {
    await logoutAdmin();
    setAdminAuth('anonymous');
  };

  return {
    route,
    setRoute,
    isWorkspaceRoute,
    isAdminRoute,
    setIsAdminRoute,
    adminAuth,
    setAdminAuth,
    adminView,
    setAdminView,
    autoSearchDecidedRef,
    urlChangeNonce,
    theme,
    handleToggleTheme,
    navigateTo,
    pushAppPath,
    handleLogout,
  };
}
