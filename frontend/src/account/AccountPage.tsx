import { useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate } from "react-router";

import { ApiError, api } from "../api/client";
import { useAuth } from "../auth/AuthProvider";
import { Alert, Button, Card, ConfirmDialog, Field, PageHeader } from "../components/ui";
import { errorMessage } from "../i18n";

const MIN = 10;
const MAX = 128;

interface Passwords {
  current: string;
  next: string;
  confirm: string;
}
type Errors = Partial<Record<keyof Passwords, string>>;

const EMPTY: Passwords = { current: "", next: "", confirm: "" };

/**
 * Password change (POST /me/password). The values live only in this component's state: no
 * mutation cache, no storage, never logged; they are cleared after a successful change.
 */
function PasswordForm() {
  const { t } = useTranslation();
  const [values, setValues] = useState<Passwords>(EMPTY);
  const [errors, setErrors] = useState<Errors>({});
  const [failure, setFailure] = useState<string | null>(null);
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const sending = useRef(false); // blocks a second submit before the re-render

  const set = (key: keyof Passwords) => (value: string) => {
    setValues((v) => ({ ...v, [key]: value }));
    setErrors((e) => ({ ...e, [key]: undefined }));
    setDone(false);
  };

  function validate(): Errors {
    const found: Errors = {};
    if (!values.current) found.current = t("account.required");
    if (!values.next) found.next = t("account.required");
    else if (values.next.length < MIN) found.next = t("account.tooShort");
    else if (values.next.length > MAX) found.next = t("account.tooLong");
    else if (values.next.trim() !== values.next) found.next = t("account.whitespace");
    else if (values.next === values.current) found.next = t("account.sameAsCurrent");
    if (!values.confirm) found.confirm = t("account.required");
    else if (values.next && values.confirm !== values.next) found.confirm = t("account.mismatch");
    return found;
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (sending.current) return;
    setFailure(null);
    setDone(false);
    const found = validate();
    setErrors(found);
    if (Object.keys(found).length) return;

    sending.current = true;
    setBusy(true);
    try {
      await api<void>("/me/password", {
        method: "POST",
        body: { current_password: values.current, new_password: values.next },
      });
      setValues(EMPTY);
      setDone(true);
    } catch (err) {
      if (err instanceof ApiError && err.code === "invalid_current_password") {
        setErrors({ current: t("errors.invalid_current_password") });
        setValues((v) => ({ ...v, current: "" }));
      } else if (err instanceof ApiError && err.code === "password_unchanged") {
        setErrors({ next: t("errors.password_unchanged") });
      } else if (err instanceof ApiError && err.status === 422 && err.errors?.some((e) => e.loc?.at(-1) === "new_password")) {
        setErrors({ next: t("errors.field.new_password") });
      } else {
        setFailure(errorMessage(err)); // 429 → rate-limit message
      }
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }

  return (
    <Card title={t("account.passwordTitle")}>
      <form onSubmit={submit} noValidate className="space-y-4">
        {done && <Alert tone="info">{t("account.passwordChanged")}</Alert>}
        {failure && <Alert>{failure}</Alert>}
        <Field label={t("account.currentPassword")} type="password" autoComplete="current-password" required
          maxLength={MAX} value={values.current} error={errors.current}
          onChange={(e) => set("current")(e.target.value)} />
        <Field label={t("account.newPassword")} type="password" autoComplete="new-password" required
          value={values.next} error={errors.next} hint={t("account.passwordHint")}
          onChange={(e) => set("next")(e.target.value)} />
        <Field label={t("account.confirmPassword")} type="password" autoComplete="new-password" required
          value={values.confirm} error={errors.confirm}
          onChange={(e) => set("confirm")(e.target.value)} />
        <div className="flex justify-end">
          <Button type="submit" disabled={busy}>{busy ? t("account.changing") : t("account.changePassword")}</Button>
        </div>
      </form>
    </Card>
  );
}

/** POST /auth/logout-all: on success the session and every cached query are dropped; on failure nothing is. */
function SessionsCard() {
  const { t } = useTranslation();
  const { logoutEverywhere } = useAuth();
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const sending = useRef(false);

  async function confirm() {
    if (sending.current) return;
    sending.current = true;
    setBusy(true);
    setFailure(null);
    try {
      await logoutEverywhere(); // signed out: the route guard takes over and shows the login page
      navigate("/login", { replace: true });
    } catch (err) {
      sending.current = false;
      setBusy(false);
      setFailure(errorMessage(err));
    }
  }

  return (
    <Card title={t("account.sessionsTitle")}>
      <p className="mb-3 text-sm text-ink-2">{t("account.sessionsHint")}</p>
      <Button variant="danger" onClick={() => { setFailure(null); setOpen(true); }}>{t("account.logoutAll")}</Button>
      <ConfirmDialog open={open} danger title={t("account.logoutAllTitle")} body={t("account.logoutAllBody")}
        confirmLabel={busy ? t("account.loggingOut") : t("account.logoutAll")} busy={busy} error={failure}
        onClose={() => { if (!busy) setOpen(false); }} onConfirm={() => void confirm()} />
    </Card>
  );
}

export function AccountPage() {
  const { t } = useTranslation();
  const { user } = useAuth();
  return (
    <main className="mx-auto max-w-2xl space-y-4 p-6">
      <PageHeader title={t("account.title")} subtitle={t("account.subtitle")}
        back={<Link to="/" className="text-sm text-accent hover:underline">← {t("account.back")}</Link>} />
      {user && (
        <div className="text-sm">
          <p className="font-medium">{user.full_name}</p>
          <p className="text-ink-2">{user.email}</p>
        </div>
      )}
      <PasswordForm />
      <SessionsCard />
    </main>
  );
}
