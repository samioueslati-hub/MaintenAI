import { useId, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";

import { DOCUMENT_TYPES, type DocumentType, type Equipment, type EquipmentDocument } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import {
  Alert,
  Button,
  Card,
  ConfirmDialog,
  Dialog,
  EmptyState,
  Field,
  SelectField,
  Spinner,
  useToast,
} from "../components/ui";
import { errorMessage, fmt } from "../i18n";
import { downloadDocument, useDeleteDocument, useDocuments, useUpdateDocument, useUploadDocument } from "./api";
import { ACCEPT, checkFile, formatBytes } from "./files";

function UploadForm({ equipment }: { equipment: Equipment }) {
  const { t } = useTranslation();
  const toast = useToast();
  const upload = useUploadDocument(equipment.id);
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [type, setType] = useState<DocumentType>("manual");
  const [problem, setProblem] = useState<string | null>(null);

  function pick(selected: File | null) {
    upload.reset();
    setFile(selected);
    const issue = selected ? checkFile(selected) : null;
    setProblem(issue ? t(`documents.problems.${issue}`) : null);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!file || problem) return;
    try {
      const document = await upload.mutateAsync({ file, documentType: type });
      toast(t("documents.uploaded", { name: document.file_name }));
      setFile(null);
      if (input.current) input.current.value = "";
    } catch {
      /* shown below */
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3 rounded-md border border-dashed border-line p-3" noValidate>
      <p className="text-sm font-medium">{t("documents.upload")}</p>
      <div className="grid gap-3 sm:grid-cols-[2fr_1fr_auto] sm:items-end">
        <div className="space-y-1.5">
          <label htmlFor="document-file" className="block text-sm">{t("documents.chooseFile")}</label>
          <input ref={input} id="document-file" type="file" accept={ACCEPT} aria-describedby="document-formats"
            aria-invalid={problem ? true : undefined} onChange={(e) => pick(e.target.files?.[0] ?? null)}
            className="block w-full text-sm file:mr-3 file:rounded-md file:border file:border-line file:bg-surface-2
              file:px-3 file:py-1.5 file:text-sm file:text-ink" />
        </div>
        <SelectField label={t("documents.type")} value={type} onChange={(e) => setType(e.target.value as DocumentType)}>
          {DOCUMENT_TYPES.map((d) => <option key={d} value={d}>{t(`documents.types.${d}`)}</option>)}
        </SelectField>
        <Button type="submit" disabled={!file || !!problem || upload.isPending}>
          {upload.isPending ? t("documents.uploading") : t("documents.upload")}
        </Button>
      </div>
      <p id="document-formats" className="text-xs text-ink-2">{t("documents.formats")}</p>
      {problem && <Alert>{problem}</Alert>}
      {upload.error && <Alert>{errorMessage(upload.error)}</Alert>}
    </form>
  );
}

function RenameDialog({ equipment, document, onClose }: {
  equipment: Equipment;
  document: EquipmentDocument;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const toast = useToast();
  const update = useUpdateDocument(equipment.id);
  const [name, setName] = useState(document.file_name);
  const [type, setType] = useState<DocumentType>(document.document_type);
  const formId = useId();

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim() || update.isPending) return;
    const body: { file_name?: string; document_type?: DocumentType } = {};
    if (name.trim() !== document.file_name) body.file_name = name.trim();
    if (type !== document.document_type) body.document_type = type;
    if (Object.keys(body).length === 0) return onClose();
    try {
      await update.mutateAsync({ documentId: document.id, ...body });
      toast(t("documents.updated"));
      onClose();
    } catch {
      /* shown in the dialog */
    }
  }

  return (
    <Dialog open title={t("documents.renameTitle")} onClose={onClose} footer={
      <>
        <Button variant="secondary" onClick={onClose}>{t("common.cancel")}</Button>
        <Button type="submit" form={formId} disabled={update.isPending || !name.trim()}>{t("common.save")}</Button>
      </>
    }>
      <form id={formId} onSubmit={(e) => void submit(e)} noValidate className="space-y-4">
        <Field label={t("documents.name")} hint={t("documents.nameHint")} value={name} maxLength={255} autoFocus
          onChange={(e) => setName(e.target.value)} />
        <SelectField label={t("documents.type")} value={type} onChange={(e) => setType(e.target.value as DocumentType)}>
          {DOCUMENT_TYPES.map((d) => <option key={d} value={d}>{t(`documents.types.${d}`)}</option>)}
        </SelectField>
        {update.error && <Alert>{errorMessage(update.error)}</Alert>}
      </form>
    </Dialog>
  );
}

export function DocumentsPanel({ equipment }: { equipment: Equipment }) {
  const { t } = useTranslation();
  const { company, can } = useCompany();
  const toast = useToast();
  const documents = useDocuments(equipment.id);
  const remove = useDeleteDocument(equipment.id);
  const [editing, setEditing] = useState<EquipmentDocument | null>(null);
  const [deleting, setDeleting] = useState<EquipmentDocument | null>(null);
  const [downloadError, setDownloadError] = useState<string | null>(null);
  const manage = can("equipment.manage") && !equipment.archived_at;

  async function get(document: EquipmentDocument) {
    setDownloadError(null);
    try {
      await downloadDocument(company.id, equipment.id, document.id);
    } catch (err) {
      setDownloadError(errorMessage(err));
    }
  }

  return (
    <Card title={t("documents.title")}>
      <div className="space-y-4">
        {manage && <UploadForm equipment={equipment} />}
        {downloadError && <Alert>{downloadError}</Alert>}
        {documents.isPending && <Spinner label={t("common.loading")} />}
        {documents.error && <Alert>{errorMessage(documents.error)}</Alert>}
        {documents.data?.length === 0 && <EmptyState title={t("documents.empty")} />}
        {documents.data && documents.data.length > 0 && (
          <ul className="divide-y divide-line">
            {documents.data.map((d) => (
              <li key={d.id} className="flex flex-wrap items-center justify-between gap-3 py-2.5">
                <div className="min-w-0">
                  <p className="truncate font-medium" title={d.file_name}>{d.file_name}</p>
                  <p className="text-xs text-ink-2">
                    {t(`documents.types.${d.document_type}`)} · {formatBytes(d.size_bytes)} · {fmt.day(d.created_at, company.timezone)}
                  </p>
                </div>
                <div className="flex flex-wrap gap-1">
                  <Button variant="secondary" onClick={() => void get(d)}
                    aria-label={`${t("documents.download")} ${d.file_name}`}>
                    <span aria-hidden>↓</span> {t("documents.download")}
                  </Button>
                  {manage && (
                    <>
                      <Button variant="ghost" onClick={() => setEditing(d)}
                        aria-label={`${t("documents.rename")} ${d.file_name}`}>{t("documents.rename")}</Button>
                      <Button variant="ghost" onClick={() => { remove.reset(); setDeleting(d); }}
                        aria-label={`${t("common.delete")} ${d.file_name}`}>{t("common.delete")}</Button>
                    </>
                  )}
                </div>
              </li>
            ))}
          </ul>
        )}
      </div>
      {editing && <RenameDialog equipment={equipment} document={editing} onClose={() => setEditing(null)} />}
      <ConfirmDialog open={!!deleting} danger title={t("documents.deleteTitle", { name: deleting?.file_name })}
        body={t("documents.deleteBody")} confirmLabel={t("common.delete")} busy={remove.isPending}
        error={remove.error ? errorMessage(remove.error) : null} onClose={() => setDeleting(null)}
        onConfirm={() => {
          if (!deleting) return;
          remove.mutate(deleting.id, {
            onSuccess: () => {
              toast(t("documents.deleted"));
              setDeleting(null);
            },
          });
        }} />
    </Card>
  );
}
