import { useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link, useLocation, useNavigate } from "react-router";

import { api } from "../api/client";
import { useAuth } from "../auth/AuthProvider";
import { Alert, Button, Field } from "../components/ui";
import { errorMessage } from "../i18n";

function AuthLayout({ title, subtitle, children }: { title: string; subtitle: string; children: ReactNode }) {
  const { t } = useTranslation();
  return (
    <main className="flex min-h-full items-center justify-center p-6">
      <div className="w-full max-w-sm">
        <p className="mb-8 text-center">
          <span className="text-xl font-bold tracking-tight">{t("app.name")}</span>
          <span className="block text-sm text-ink-2">{t("app.tagline")}</span>
        </p>
        <div className="rounded-lg border border-line bg-surface p-6 shadow-sm">
          <h1 className="text-lg font-semibold">{title}</h1>
          <p className="mb-5 text-sm text-ink-2">{subtitle}</p>
          {children}
        </div>
      </div>
    </main>
  );
}

export function LoginPage() {
  const { t } = useTranslation();
  const { login, expired, signedOutEverywhere } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const registered = (location.state as { registered?: boolean } | null)?.registered;
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await login(email.trim(), password);
      const from = (location.state as { from?: string } | null)?.from;
      navigate(from && from.startsWith("/") && !from.startsWith("//") ? from : "/", { replace: true });
    } catch (err) {
      setError(errorMessage(err));
      setPassword("");
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthLayout title={t("auth.loginTitle")} subtitle={t("auth.loginSubtitle")}>
      <form onSubmit={submit} className="space-y-4" noValidate>
        {expired && !error && <Alert tone="info">{t("auth.sessionExpired")}</Alert>}
        {registered && !error && <Alert tone="info">{t("auth.registered")}</Alert>}
        {signedOutEverywhere && !error && <Alert tone="info">{t("auth.signedOutEverywhere")}</Alert>}
        {error && <Alert>{error}</Alert>}
        <Field label={t("auth.email")} type="email" autoComplete="username" required value={email}
          onChange={(e) => setEmail(e.target.value)} autoFocus />
        <Field label={t("auth.password")} type="password" autoComplete="current-password" required
          value={password} onChange={(e) => setPassword(e.target.value)} />
        <Button type="submit" className="w-full" disabled={busy || !email || !password}>
          {busy ? t("auth.loggingIn") : t("auth.login")}
        </Button>
      </form>
      <p className="mt-5 text-center text-sm text-ink-2">
        {t("auth.noAccount")}{" "}
        <Link to="/register" className="font-medium text-accent hover:underline">{t("auth.createAccount")}</Link>
      </p>
    </AuthLayout>
  );
}

export function RegisterPage() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await api("/auth/register", {
        method: "POST",
        auth: false,
        body: { email: email.trim(), password, full_name: fullName.trim(), preferred_language: "fr" },
      });
      navigate("/login", { replace: true, state: { registered: true } });
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <AuthLayout title={t("auth.registerTitle")} subtitle={t("auth.registerSubtitle")}>
      <form onSubmit={submit} className="space-y-4" noValidate>
        {error && <Alert>{error}</Alert>}
        <Field label={t("auth.fullName")} autoComplete="name" required value={fullName}
          onChange={(e) => setFullName(e.target.value)} autoFocus />
        <Field label={t("auth.email")} type="email" autoComplete="email" required value={email}
          onChange={(e) => setEmail(e.target.value)} />
        <Field label={t("auth.password")} type="password" autoComplete="new-password" required minLength={10}
          maxLength={128} hint={t("auth.passwordHint")} value={password} onChange={(e) => setPassword(e.target.value)} />
        <Button type="submit" className="w-full"
          disabled={busy || !fullName.trim() || !email || password.length < 10}>
          {busy ? t("auth.registering") : t("auth.register")}
        </Button>
      </form>
      <p className="mt-5 text-center text-sm text-ink-2">
        {t("auth.haveAccount")}{" "}
        <Link to="/login" className="font-medium text-accent hover:underline">{t("auth.login")}</Link>
      </p>
    </AuthLayout>
  );
}
