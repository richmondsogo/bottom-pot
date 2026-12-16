import React, { useState } from 'react';
import { Button } from './ui/button';
import { Input } from './ui/input';
import { FieldSet, Field, FieldLabel } from './ui/field';
import { loginAdmin } from '../lib/adminAuth';
import { LogoSymbol } from './BottomPotLogo';

interface AdminLoginProps {
  onLoginSuccess: () => void;
}

export const AdminLogin: React.FC<AdminLoginProps> = ({ onLoginSuccess }) => {
  const [password, setPassword] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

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
      setErrorMessage(result.message || 'Login failed. Please check your credentials.');
    }
  };

  return (
    <div
      className="min-h-screen w-full flex items-center justify-center px-6 py-12 transition-colors duration-150"
      style={{ backgroundColor: 'var(--bg)' }}
    >
      <div className="w-full max-w-[440px] flex flex-col gap-8">
        {/* Brand header */}
        <div className="flex items-center gap-2.5 select-none text-[var(--ink)]">
          <LogoSymbol className="h-5 w-auto shrink-0 text-[var(--ink)]" />
          <span className="text-[16px] font-semibold tracking-[-0.02em]">Bottom Pot</span>
          <span className="text-[13px] font-mono text-[var(--ink-subtle)] ml-auto" title="Administrator Access">
            ADMIN
          </span>
        </div>

        <div className="flex flex-col gap-2">
          <h1 className="text-[28px] sm:text-[32px] font-semibold tracking-[-0.03em] leading-[1.1] text-[var(--ink)]">
            Sign in to Admin
          </h1>
          <p className="text-[15.5px] text-[var(--ink-muted)] leading-relaxed">
            Enter your administrator password to access pipeline controls.
          </p>
        </div>

        {/* Error Alert */}
        {errorMessage && (
          <div
            role="alert"
            className="p-4 rounded-lg text-[14px] border border-destructive/40 bg-destructive/10 text-destructive"
          >
            {errorMessage}
          </div>
        )}

        <form onSubmit={handleSubmit}>
          <FieldSet className="gap-5">
            <Field>
              <FieldLabel
                htmlFor="admin-password"
                className="text-[14px] font-medium text-[var(--ink)]"
              >
                Password
              </FieldLabel>
              <Input
                id="admin-password"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                disabled={isSubmitting}
                required
                className="h-11 px-3.5 rounded-lg border-[var(--border)] bg-[var(--surface)] text-[15px] text-[var(--ink)] focus-visible:border-[var(--border-strong)] focus-visible:ring-0"
                placeholder="Enter admin password"
              />
            </Field>

            <Button
              type="submit"
              disabled={isSubmitting || !password.trim()}
              className="h-11 w-full rounded-full border border-transparent bg-[var(--ink)] text-[var(--bg)] hover:bg-[var(--ink)]/90 font-medium text-[15px] transition-colors cursor-pointer select-none"
            >
              {isSubmitting ? 'Verifying…' : 'Access Admin Workspace'}
            </Button>
          </FieldSet>
        </form>

        <div className="pt-5 border-t border-[var(--border)]">
          <a
            href="/"
            className="text-[14px] text-[var(--ink-muted)] hover:text-[var(--ink)] transition-colors"
          >
            ← Back to Bottom Pot
          </a>
        </div>
      </div>
    </div>
  );
};
