import { useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams } from "react-router";

import { PRIORITIES, type MaintenanceRequestDetail, type Priority, type RequestAttachment } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import {
  Alert,
  Button,
  Card,
  ConfirmDialog,
  Dialog,
  Field,
  PageHeader,
  SelectField,
  Spinner,
  TextArea,
  useToast,
} from "../components/ui";
import { ArchivedBadge } from "../equipment/badges";
import { ACCEPT, checkFile, formatBytes } from "../equipment/files";
import { errorMessage, fmt } from "../i18n";
import {
  downloadAttachment,
  useAttachments,
  useConvertRequest,
  useDeleteAttachment,
  useRequest,
  useReviewRequest,
  useUploadAttachment,
  useWorkOrders,
} from "./api";
import { PriorityBadge, RequestStatusBadge, WorkOrderStatusBadge } from "./badges";
import { AssigneePicker, ChecklistEditor, Detail, personName, Timeline } from "./components";
import { requestRights } from "./rules";
import { endOfDayIso } from "./time";

/** Approve (optional note) or reject (reason required). */
function DecisionDialog({ request, kind, onClose }: {
  request: MaintenanceRequestDetail;
  kind: "approve" | "reject";
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const toast = useToast();
  const review = useReviewRequest(request.id);
  const [text, setText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const formId = "decision-form";

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (kind === "reject" && !text.trim()) {
      setError(t("maintenance.form.required"));
      return;
    }
    try {
      await review.mutateAsync(kind === "reject"
        ? { action: "reject", reason: text.trim() }
        : { action: "approve", note: text.trim() || null });
      toast(t(kind === "reject" ? "requests.rejected" : "requests.approved", { reference: request.reference }));
      onClose();
    } catch {
      /* shown below */
    }
  }

  return (
    <Dialog open title={t(kind === "reject" ? "requests.rejectTitle" : "requests.approveTitle", { reference: request.reference })}
      onClose={onClose} footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={review.isPending}>{t("common.cancel")}</Button>
          <Button type="submit" form={formId} variant={kind === "reject" ? "danger" : "primary"} disabled={review.isPending}>
            {t(kind === "reject" ? "requests.reject" : "requests.approve")}
          </Button>
        </>
      }>
      <form id={formId} onSubmit={(e) => void submit(e)} noValidate className="space-y-3">
        <TextArea label={t(kind === "reject" ? "requests.rejectReason" : "requests.approveNote")}
          required={kind === "reject"} maxLength={2000} value={text} autoFocus error={error}
          hint={kind === "reject" ? t("requests.rejectHint") : undefined}
          onChange={(e) => { setText(e.target.value); setError(null); }} />
        {review.error && <Alert>{errorMessage(review.error)}</Alert>}
      </form>
    </Dialog>
  );
}

/** Creates the corrective work order and converts the request, in one API call (one transaction). */
function ConvertDialog({ request, onClose }: { request: MaintenanceRequestDetail; onClose: () => void }) {
  const { t } = useTranslation();
  const { can, company } = useCompany();
  const toast = useToast();
  const navigate = useNavigate();
  const convert = useConvertRequest(request.id);
  const [title, setTitle] = useState(request.title);
  const [priority, setPriority] = useState<Priority>(request.priority);
  const [due, setDue] = useState("");
  const [assignees, setAssignees] = useState<string[]>([]);
  const [tasks, setTasks] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const [titleError, setTitleError] = useState<string | null>(null);
  const formId = "convert-form";

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!title.trim()) {
      setTitleError(t("maintenance.form.required"));
      return;
    }
    try {
      const wo = await convert.mutateAsync({
        title: title.trim(),
        priority,
        due_at: due ? endOfDayIso(due, company.timezone) : null,
        ...(assignees.length && { assignee_membership_ids: assignees }),
        ...(tasks.length && { tasks }),
        note: note.trim() || null,
      });
      toast(t("requests.converted", { reference: wo.reference }));
      navigate(`../../work-orders/${wo.id}`, { relative: "path" });
    } catch {
      /* shown below */
    }
  }

  return (
    <Dialog open title={t("requests.convertTitle", { reference: request.reference })} onClose={onClose} footer={
      <>
        <Button variant="secondary" onClick={onClose} disabled={convert.isPending}>{t("common.cancel")}</Button>
        <Button type="submit" form={formId} disabled={convert.isPending}>
          {convert.isPending ? t("common.saving") : t("requests.convert")}
        </Button>
      </>
    }>
      <form id={formId} onSubmit={(e) => void submit(e)} noValidate className="space-y-4">
        <p className="text-sm text-ink-2">{t("requests.convertBody")}</p>
        <Field label={t("maintenance.fields.title")} required maxLength={200} value={title} error={titleError}
          onChange={(e) => { setTitle(e.target.value); setTitleError(null); }} />
        <div className="grid gap-4 sm:grid-cols-2">
          <SelectField label={t("maintenance.priority")} value={priority} onChange={(e) => setPriority(e.target.value as Priority)}>
            {PRIORITIES.map((p) => <option key={p} value={p}>{t(`maintenance.priorities.${p}`)}</option>)}
          </SelectField>
          <Field label={t("maintenance.fields.dueDate")} type="date" value={due} onChange={(e) => setDue(e.target.value)}
            hint={t("maintenance.dueHint", { tz: company.timezone })} />
        </div>
        {can("work_order.assign") && <AssigneePicker value={assignees} onChange={setAssignees} />}
        <ChecklistEditor label={t("maintenance.fields.checklist")} value={tasks} onChange={setTasks} />
        <TextArea label={t("requests.convertNote")} maxLength={2000} value={note} onChange={(e) => setNote(e.target.value)} />
        {convert.error && <Alert>{errorMessage(convert.error)}</Alert>}
      </form>
    </Dialog>
  );
}

function Attachments({ request, canAttach }: { request: MaintenanceRequestDetail; canAttach: boolean }) {
  const { t } = useTranslation();
  const { company, can, membership_id } = useCompany();
  const toast = useToast();
  const list = useAttachments(request.id);
  const upload = useUploadAttachment(request.id);
  const remove = useDeleteAttachment(request.id);
  const input = useRef<HTMLInputElement>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<RequestAttachment | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const open = requestRights(request, { can, membership_id }).open;

  async function pick(file: File | null) {
    upload.reset();
    setProblem(null);
    if (!file) return;
    const issue = checkFile(file);
    if (issue) {
      setProblem(t(`documents.problems.${issue}`));
      return;
    }
    try {
      const saved = await upload.mutateAsync(file);
      toast(t("documents.uploaded", { name: saved.file_name }));
    } catch {
      /* shown below */
    } finally {
      if (input.current) input.current.value = "";
    }
  }

  async function get(attachment: RequestAttachment) {
    setDownloadError(null);
    try {
      await downloadAttachment(company.id, request.id, attachment.id);
    } catch (err) {
      setDownloadError(errorMessage(err));
    }
  }

  const canDelete = (a: RequestAttachment) => open
    && (can("maintenance_request.review") || a.uploaded_by?.membership_id === membership_id);

  return (
    <Card title={t("requests.attachments")}>
      <div className="space-y-3">
        {canAttach && (
          <div className="space-y-1.5 rounded-md border border-dashed border-line p-3">
            <label htmlFor="attachment-file" className="block text-sm font-medium">{t("requests.addAttachment")}</label>
            <input ref={input} id="attachment-file" type="file" accept={ACCEPT} disabled={upload.isPending}
              aria-describedby="attachment-formats" aria-invalid={problem ? true : undefined}
              onChange={(e) => void pick(e.target.files?.[0] ?? null)}
              className="block w-full text-sm file:mr-3 file:rounded-md file:border file:border-line file:bg-surface-2
                file:px-3 file:py-1.5 file:text-sm file:text-ink" />
            <p id="attachment-formats" className="text-xs text-ink-2">
              {upload.isPending ? t("documents.uploading") : t("requests.attachmentFormats")}
            </p>
            {problem && <Alert>{problem}</Alert>}
            {upload.error && <Alert>{errorMessage(upload.error)}</Alert>}
          </div>
        )}
        {downloadError && <Alert>{downloadError}</Alert>}
        {list.isPending && <Spinner label={t("common.loading")} />}
        {list.error && <Alert>{errorMessage(list.error)}</Alert>}
        {list.data?.length === 0 && <p className="text-sm text-ink-2">{t("requests.noAttachments")}</p>}
        {list.data && list.data.length > 0 && (
          <ul className="divide-y divide-line">
            {list.data.map((a) => (
              <li key={a.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <div className="min-w-0">
                  <p className="truncate text-sm font-medium" title={a.file_name}>
                    <span aria-hidden>{a.attachment_type === "photo" ? "🖼 " : "📄 "}</span>{a.file_name}
                  </p>
                  <p className="text-xs text-ink-2">
                    {formatBytes(a.size_bytes)} · {fmt.day(a.created_at, company.timezone)}
                    {a.uploaded_by && ` · ${personName(a.uploaded_by, "—")}`}
                  </p>
                </div>
                <div className="flex gap-1">
                  <Button variant="secondary" onClick={() => void get(a)} aria-label={`${t("documents.download")} ${a.file_name}`}>
                    <span aria-hidden>↓</span> {t("documents.download")}
                  </Button>
                  {canDelete(a) && (
                    <Button variant="ghost" onClick={() => { remove.reset(); setDeleting(a); }}
                      aria-label={`${t("common.delete")} ${a.file_name}`}>{t("common.delete")}</Button>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
      <ConfirmDialog open={!!deleting} danger title={t("documents.deleteTitle", { name: deleting?.file_name })}
        body={t("documents.deleteBody")} confirmLabel={t("common.delete")} busy={remove.isPending}
        error={remove.error ? errorMessage(remove.error) : null} onClose={() => setDeleting(null)}
        onConfirm={() => deleting && remove.mutate(deleting.id, {
          onSuccess: () => { toast(t("documents.deleted")); setDeleting(null); },
        })} />
    </Card>
  );
}

function LinkedWorkOrders({ request }: { request: MaintenanceRequestDetail }) {
  const { t } = useTranslation();
  const { can } = useCompany();
  const visible = can("work_order.view") && request.work_order_ids.length > 0;
  const list = useWorkOrders({ request_id: request.id, limit: 50, offset: 0 }, visible);
  if (!visible) return null;
  return (
    <Card title={t("requests.workOrders")}>
      {list.isPending && <Spinner label={t("common.loading")} />}
      {list.error && <Alert>{errorMessage(list.error)}</Alert>}
      {list.data && (
        <ul className="divide-y divide-line">
          {list.data.items.map((wo) => (
            <li key={wo.id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
              <Link to={`../../work-orders/${wo.id}`} relative="path" className="text-accent hover:underline">
                <span className="font-mono">{wo.reference}</span> · {wo.title}
              </Link>
              <WorkOrderStatusBadge status={wo.status} />
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

export function RequestDetailPage() {
  const { t } = useTranslation();
  const { requestId = "" } = useParams();
  const company = useCompany();
  const toast = useToast();
  const request = useRequest(requestId);
  const review = useReviewRequest(requestId);
  const [dialog, setDialog] = useState<"approve" | "reject" | "convert" | null>(null);

  const back = (
    <Link to=".." relative="path" className="text-sm text-ink-2 hover:text-ink hover:underline">← {t("requests.back")}</Link>
  );
  if (request.isPending) return <Spinner label={t("common.loading")} />;
  if (request.error) return <div className="space-y-3">{back}<Alert>{errorMessage(request.error)}</Alert></div>;
  const r = request.data;
  const rights = requestRights(r, company);
  const tz = company.company.timezone;

  return (
    <div className="space-y-4">
      <PageHeader back={back}
        title={<><span className="font-mono">{r.reference}</span> · {r.title}</>}
        subtitle={<span className="inline-flex flex-wrap items-center gap-3">
          <RequestStatusBadge status={r.status} />
          <PriorityBadge priority={r.priority} />
        </span>}
        actions={<>
          {rights.startReview && (
            <Button variant="secondary" disabled={review.isPending}
              onClick={() => review.mutate({ action: "review" }, { onSuccess: () => toast(t("requests.reviewStarted")) })}>
              {t("requests.startReview")}
            </Button>
          )}
          {rights.approve && <Button variant="secondary" onClick={() => setDialog("approve")}>{t("requests.approve")}</Button>}
          {rights.convert && <Button onClick={() => setDialog("convert")}>{t("requests.convert")}</Button>}
          {rights.extraWorkOrder && !rights.convert && (
            <Link to={`../../work-orders/new?request_id=${r.id}`} relative="path"
              className="rounded-md border border-line bg-surface px-3.5 py-2 text-sm font-medium hover:bg-surface-2">
              {t("requests.extraWorkOrder")}
            </Link>
          )}
          {rights.edit && (
            <Link to="edit" className="rounded-md border border-line bg-surface px-3.5 py-2 text-sm font-medium hover:bg-surface-2">
              {t("common.edit")}
            </Link>
          )}
          {rights.reject && <Button variant="ghost" onClick={() => setDialog("reject")}>{t("requests.reject")}</Button>}
        </>} />

      {review.error && <Alert>{errorMessage(review.error)}</Alert>}
      {r.status === "rejected" && (
        <Alert>{t("requests.rejectedBanner", { reason: r.rejection_reason ?? "—" })}</Alert>
      )}
      {r.status === "converted" && <Alert tone="info">{t("requests.convertedBanner")}</Alert>}

      <div className="grid gap-4 lg:grid-cols-[2fr_1fr]">
        <div className="space-y-4">
          <Card>
            <dl className="grid gap-4 sm:grid-cols-2">
              <Detail label={t("maintenance.fields.equipment")}>
                {company.can("equipment.view") ? (
                  <Link to={`../../equipment/${r.equipment.id}`} relative="path" className="text-accent hover:underline">
                    <span className="font-mono">{r.equipment.asset_code}</span> · {r.equipment.name}
                  </Link>
                ) : <><span className="font-mono">{r.equipment.asset_code}</span> · {r.equipment.name}</>}
                {r.equipment.archived && <span className="ml-2"><ArchivedBadge /></span>}
              </Detail>
              <Detail label={t("requests.requestedBy")}>
                {personName(r.requested_by, t("maintenance.unknownPerson"))} · {fmt.dateTime(r.created_at, tz)}
              </Detail>
              {r.reviewed_by && (
                <Detail label={t("requests.reviewedBy")}>
                  {personName(r.reviewed_by, t("maintenance.unknownPerson"))}
                  {r.reviewed_at && ` · ${fmt.dateTime(r.reviewed_at, tz)}`}
                </Detail>
              )}
            </dl>
            <div className="mt-4 border-t border-line pt-3">
              <p className="mb-1 text-xs text-ink-2">{t("requests.description")}</p>
              <p className="whitespace-pre-line text-sm">{r.description}</p>
            </div>
          </Card>
          <LinkedWorkOrders request={r} />
          <Attachments request={r} canAttach={rights.attach} />
        </div>
        <Timeline entries={r.status_history} label={(s) => t(`maintenance.requestStatuses.${s}`, { defaultValue: s })} />
      </div>

      {(dialog === "approve" || dialog === "reject") && (
        <DecisionDialog request={r} kind={dialog} onClose={() => setDialog(null)} />
      )}
      {dialog === "convert" && <ConvertDialog request={r} onClose={() => setDialog(null)} />}
    </div>
  );
}

