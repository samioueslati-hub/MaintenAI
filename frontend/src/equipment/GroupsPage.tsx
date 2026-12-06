import { useId, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";

import type { Group } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import {
  Alert,
  Button,
  ConfirmDialog,
  Dialog,
  EmptyState,
  Field,
  PageHeader,
  Spinner,
  TextArea,
  useToast,
} from "../components/ui";
import { errorMessage } from "../i18n";
import { useGroupAction, useGroups, useSaveGroup, type GroupKind } from "./api";
import { ArchivedBadge } from "./badges";

/** Departments are managed with department.manage, categories with equipment.manage. */
const CONFIG = {
  departments: { kind: "departments", permission: "department.manage", filter: "department_id", text: "groups.departments" },
  categories: { kind: "equipment-categories", permission: "equipment.manage", filter: "category_id", text: "groups.categories" },
} as const;

function GroupDialog({ kind, text, group, onClose }: {
  kind: GroupKind;
  text: string;
  group: Group | null;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const toast = useToast();
  const save = useSaveGroup(kind);
  const [name, setName] = useState(group?.name ?? "");
  const [description, setDescription] = useState(group?.description ?? "");
  const formId = useId();

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!name.trim() || save.isPending) return;
    const body = group
      ? {
          ...(name.trim() !== group.name ? { name: name.trim() } : {}),
          ...((description.trim() || null) !== group.description ? { description: description.trim() || null } : {}),
        }
      : { name: name.trim(), description: description.trim() || null };
    if (group && Object.keys(body).length === 0) return onClose();
    try {
      await save.mutateAsync({ id: group?.id, ...body });
      toast(group ? t("groups.updated") : t(`${text}.created`));
      onClose();
    } catch {
      /* shown in the dialog */
    }
  }

  return (
    <Dialog open title={group ? t(`${text}.editTitle`) : t(`${text}.new`)} onClose={onClose} footer={
      <>
        <Button variant="secondary" onClick={onClose}>{t("common.cancel")}</Button>
        <Button type="submit" form={formId} disabled={save.isPending || !name.trim()}>
          {save.isPending ? t("common.saving") : t("common.save")}
        </Button>
      </>
    }>
      <form id={formId} onSubmit={(e) => void submit(e)} noValidate className="space-y-4">
        <Field label={t("groups.name")} required maxLength={150} value={name} autoFocus
          onChange={(e) => setName(e.target.value)} />
        <TextArea label={t("groups.description")} maxLength={2000} value={description}
          onChange={(e) => setDescription(e.target.value)} />
        {save.error && <Alert>{errorMessage(save.error)}</Alert>}
      </form>
    </Dialog>
  );
}

export function GroupsPage({ type }: { type: keyof typeof CONFIG }) {
  const { t } = useTranslation();
  const { can } = useCompany();
  const toast = useToast();
  const { kind, permission, filter, text } = CONFIG[type];
  const [showArchived, setShowArchived] = useState(false);
  const groups = useGroups(kind, showArchived);
  const action = useGroupAction(kind);
  const [editing, setEditing] = useState<Group | "new" | null>(null);
  const [archiving, setArchiving] = useState<Group | null>(null);
  const manage = can(permission);

  return (
    <div className="space-y-4">
      <PageHeader title={t(`${text}.title`)} subtitle={t(`${text}.subtitle`)}
        actions={manage && <Button onClick={() => setEditing("new")}><span aria-hidden>+</span> {t(`${text}.new`)}</Button>} />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <label className="inline-flex items-center gap-2 text-sm">
          <input type="checkbox" checked={showArchived} onChange={(e) => setShowArchived(e.target.checked)}
            className="size-4 accent-[var(--accent)]" />
          {t("groups.showArchived")}
        </label>
        {!manage && <p className="text-xs text-ink-2">{t("groups.readOnly")}</p>}
      </div>
      {action.error && !archiving && <Alert>{errorMessage(action.error)}</Alert>}
      {groups.isPending && <Spinner label={t("common.loading")} />}
      {groups.error && <Alert>{errorMessage(groups.error)}</Alert>}
      {groups.data?.length === 0 && <EmptyState title={t(`${text}.empty`)} />}
      {groups.data && groups.data.length > 0 && (
        <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-surface">
          {groups.data.map((g) => (
            <li key={g.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
              <div className="min-w-0">
                <p className="font-medium">
                  {g.name} {g.archived_at && <ArchivedBadge />}
                </p>
                {g.description && <p className="text-sm text-ink-2">{g.description}</p>}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Link to={`..?${filter}=${g.id}`} relative="path"
                  className="text-sm text-ink-2 hover:text-ink hover:underline"
                  aria-label={`${t("groups.equipmentCount")} : ${g.equipment_count ?? 0} (${g.name})`}>
                  <span className="tabular font-medium text-ink">{g.equipment_count ?? 0}</span> {t("groups.equipmentCount")}
                </Link>
                {manage && !g.archived_at && (
                  <>
                    <Button variant="ghost" onClick={() => setEditing(g)} aria-label={`${t("common.edit")} ${g.name}`}>
                      {t("common.edit")}
                    </Button>
                    <Button variant="ghost" onClick={() => { action.reset(); setArchiving(g); }}
                      aria-label={`${t("common.archive")} ${g.name}`}>{t("common.archive")}</Button>
                  </>
                )}
                {manage && g.archived_at && (
                  <Button variant="ghost" disabled={action.isPending} aria-label={`${t("common.restore")} ${g.name}`}
                    onClick={() => action.mutate({ id: g.id, action: "restore" },
                      { onSuccess: () => toast(t("groups.restored")) })}>
                    {t("common.restore")}
                  </Button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {editing && (
        <GroupDialog kind={kind} text={text} group={editing === "new" ? null : editing} onClose={() => setEditing(null)} />
      )}
      <ConfirmDialog open={!!archiving} title={t(`${text}.archiveTitle`, { name: archiving?.name })}
        body={t("groups.archiveBody")} confirmLabel={t("common.archive")} busy={action.isPending}
        error={action.error ? errorMessage(action.error) : null} onClose={() => setArchiving(null)}
        onConfirm={() => archiving && action.mutate({ id: archiving.id, action: "archive" }, {
          onSuccess: () => {
            toast(t("groups.archived"));
            setArchiving(null);
          },
        })} />
    </div>
  );
}
