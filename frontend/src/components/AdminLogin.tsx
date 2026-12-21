import React, { useEffect, useRef, useState } from 'react';
import { ArrowLeft, Eye, EyeOff, Moon, Sun } from 'lucide-react';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { FieldSet, Field, FieldLabel } from './ui/field';
import { loginAdmin } from '../lib/adminAuth';
import { LogoSymbol } from './BottomPotLogo';
import type { AppRoute } from '../lib/router';

export interface AdminLoginProps {
  onLoginSuccess: () => void;
  theme?: 'light' | 'dark';
  onToggleTheme?: () => void;
  onNavigate?: (route: AppRoute) => void;
}

export const AdminLogin: React.FC<AdminLoginProps> = ({
  onLoginSuccess,
  theme = 'light',
  onToggleTheme,
  onNavigate,
}) => {
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const passwordInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (typeof window !== 'undefined' && window.matchMedia('(pointer: fine)').matches) {
      passwordInputRef.current?.focus({ preventScroll: true });
    }
  }, []);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!password.trim() || isSubmitting) return;

    setIsSubmitting(true);
    setErrorMessage(null);

    const result = await loginAdmin(password);
    setIsSubmitting(false);

    if (result.success) {
      onLoginSuccess();
    } else {
      setErrorMessage(result.message || 'Sign in failed. Please check your password.');
      passwordInputRef.current?.focus();
    }
  };

  const handleHomeClick = (e: React.MouseEvent<HTMLAnchorElement>) => {
    if (!onNavigate) return;
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) return;
    e.preventDefault();
    onNavigate('home');
  };

  return (
    <div
      className="min-h-screen w-full flex flex-col bg-[var(--bg)] text-[var(--ink)] transition-colors duration-150"
      data-testid="admin-login-page"
    >
      {/* Minimal top bar aligned to the unified page shell */}
      <header
        className="w-full border-b border-[var(--border-subtle)] bg-[var(--bg)]"
        style={{ height: 'var(--header-height)' }}
      >
        <div className="page-shell h-full flex items-center justify-between gap-4">
          <a
            href="/"
            onClick={handleHomeClick}
            aria-label="Bottom Pot home"
            className="h-9 max-md:h-11 px-2 -ml-2 rounded-md inline-flex items-center gap-2.5 select-none text-[var(--ink)] hover:bg-[var(--surface-hover)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] transition-[background-color,transform] duration-140 ease-out active:scale-[0.97] motion-reduce:transform-none"
          >
            <LogoSymbol className="h-5 w-auto shrink-0 text-[var(--logo-symbol)]" />
            <span className="text-[15.5px] font-semibold tracking-[-0.024em] text-[var(--ink)]">
              Bottom Pot
            </span>
          </a>

          {onToggleTheme && (
            <Button
              type="button"
              variant="ghost"
              size="icon-sm"
              onClick={onToggleTheme}
              className="max-md:size-11 text-[var(--ink-muted)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)] border border-transparent hover:border-[var(--border)] cursor-pointer"
              title={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}
              aria-label="Toggle theme"
            >
              {theme === 'dark' ? (
                <Sun className="size-4" aria-hidden="true" />
              ) : (
                <Moon className="size-4" aria-hidden="true" />
              )}
            </Button>
          )}
        </div>
      </header>

      {/* Open editorial sign-in column directly on the canvas */}
      <main className="flex-1 w-full flex items-center justify-center px-6 py-12 sm:py-20">
        <div className="w-full max-w-[380px] flex flex-col gap-7 bp-fade-up">
          <div className="flex flex-col gap-2">
            <h1 className="text-[28px] sm:text-[32px] font-semibold tracking-[-0.032em] leading-[1.1] text-[var(--ink)]">
              Admin sign in
            </h1>
            <p className="text-[15px] text-[var(--ink-muted)] leading-relaxed">
              Enter the administrator password to open Operations Control Center.
            </p>
          </div>

          {errorMessage && (
            <div
              role="alert"
              aria-live="polite"
              className="rounded-md border border-[var(--destructive)]/30 bg-[var(--destructive)]/8 px-3.5 py-2.5 text-[14px] leading-snug text-[var(--destructive)]"
            >
              {errorMessage}
            </div>
          )}

          <form onSubmit={handleSubmit}>
            <FieldSet className="gap-5">
              <Field className="gap-2">
                <FieldLabel
                  htmlFor="admin-password"
                  className="text-[13.5px] font-medium text-[var(--ink)]"
                >
                  Password
                </FieldLabel>
                <div className="relative">
                  <Input
                    ref={passwordInputRef}
                    id="admin-password"
                    type={showPassword ? 'text' : 'password'}
                    autoComplete="current-password"
                    value={password}
                    onChange={(e) => {
                      setPassword(e.target.value);
                      if (errorMessage) setErrorMessage(null);
                    }}
                    disabled={isSubmitting}
                    aria-invalid={Boolean(errorMessage)}
                    required
                    className="h-11 rounded-md border-[var(--border-strong)] bg-[var(--surface)] pl-3.5 pr-11 text-[15px] text-[var(--ink)] placeholder:text-[var(--ink-subtle)] focus-visible:border-[var(--ring)] focus-visible:ring-2 focus-visible:ring-[var(--ring)]/25"
                    placeholder="Enter administrator password"
                  />
                  <button
                    type="button"
                    onClick={() => setShowPassword((prev) => !prev)}
                    disabled={isSubmitting}
                    aria-label={showPassword ? 'Hide password' : 'Show password'}
                    aria-pressed={showPassword}
                    className="absolute right-1.5 top-1/2 -translate-y-1/2 size-8 rounded-sm inline-flex items-center justify-center text-[var(--ink-subtle)] hover:text-[var(--ink)] hover:bg-[var(--surface-hover)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] transition-colors cursor-pointer disabled:pointer-events-none disabled:opacity-40"
                  >
                    {showPassword ? (
                      <EyeOff className="size-4" aria-hidden="true" />
                    ) : (
                      <Eye className="size-4" aria-hidden="true" />
                    )}
                  </button>
                </div>
              </Field>

              <Button
                type="submit"
                disabled={isSubmitting || !password.trim()}
                className="h-11 w-full rounded-md border border-transparent bg-[var(--ink)] text-[var(--bg)] hover:bg-[var(--ink)]/90 font-medium text-[15px] tracking-[-0.01em] focus-visible:ring-2 focus-visible:ring-[var(--ring)] focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--bg)] transition-[background-color,opacity,transform] duration-140 ease-out active:scale-[0.98] motion-reduce:transform-none cursor-pointer select-none"
              >
                {isSubmitting ? 'Signing in…' : 'Sign in'}
              </Button>
            </FieldSet>
          </form>

          <div className="pt-6 border-t border-[var(--border)]">
            <a
              href="/"
              onClick={handleHomeClick}
              className="inline-flex items-center gap-1.5 py-2 -my-2 text-[14px] text-[var(--ink-muted)] hover:text-[var(--ink)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--ring)] rounded-sm transition-colors"
            >
              <ArrowLeft className="size-3.5 shrink-0" aria-hidden="true" />
              <span>Back to Bottom Pot</span>
            </a>
          </div>
        </div>
      </main>
    </div>
  );
};
