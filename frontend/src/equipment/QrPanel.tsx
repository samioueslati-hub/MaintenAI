import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { download, fetchBlob } from "../api/client";
import type { Equipment } from "../api/types";
import { useCompany } from "../company/CompanyContext";
import { Alert, Button, Card, ConfirmDialog, Spinner, useToast } from "../components/ui";
import { errorMessage } from "../i18n";
import { useEquipmentAction } from "./api";

/** The label image comes from the API (bearer-authenticated), shown through an object URL.
 * It is rendered with <img>, where SVG cannot run scripts. */
function useQrImage(equipment: Equipment) {
  const { company } = useCompany();
  const query = useQuery({
    // Keyed by token (not under the equipment keys): a regenerated code is a new image,
    // and invalidating equipment data never refetches the old one.
    queryKey: ["qr-image", company.id, equipment.id, equipment.qr_token],
    queryFn: ({ signal }) => fetchBlob(`/companies/${company.id}/equipment/${equipment.id}/qr`,
      { format: "svg", scale: 8 }, signal),
    staleTime: Infinity,
  });
  const [url, setUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!query.data) return;
    const objectUrl = URL.createObjectURL(query.data);
    setUrl(objectUrl);
    return () => URL.revokeObjectURL(objectUrl);
  }, [query.data]);
  return { ...query, url };
}

export function QrPanel({ equipment }: { equipment: Equipment }) {
  const { t } = useTranslation();
  const { company, can } = useCompany();
  const toast = useToast();
  const image = useQrImage(equipment);
  const regenerate = useEquipmentAction(equipment.id);
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const path = `/companies/${company.id}/equipment/${equipment.id}/qr`;

  async function save(format: "svg" | "png") {
    setError(null);
    try {
      await download(path, { format, scale: format === "png" ? 12 : 8 });
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  return (
    <Card title={t("qr.title")}>
      <div className="grid gap-6 md:grid-cols-[auto_1fr]">
        {/* The printable label: only this block is printed (see index.css @media print). */}
        <figure className="qr-label mx-auto w-56 rounded-lg border border-line bg-white p-4 text-center text-black">
          {image.isPending && <Spinner label={t("common.loading")} />}
          {image.url && <img src={image.url} alt={t("qr.alt", { code: equipment.asset_code })} className="mx-auto w-full" />}
          <figcaption className="mt-2">
            <span className="block font-mono text-lg font-bold">{equipment.asset_code}</span>
            <span className="block truncate text-xs">{equipment.name}</span>
            <span className="block text-[10px] text-neutral-500">{company.name}</span>
          </figcaption>
        </figure>
        <div className="space-y-3">
          <p className="text-sm text-ink-2">{t("qr.help")}</p>
          {image.error && <Alert>{errorMessage(image.error)}</Alert>}
          {error && <Alert>{error}</Alert>}
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" onClick={() => window.print()} disabled={!image.url}>
              <span aria-hidden>⎙</span> {t("qr.print")}
            </Button>
            <Button variant="secondary" onClick={() => void save("svg")}>{t("qr.downloadSvg")}</Button>
            <Button variant="secondary" onClick={() => void save("png")}>{t("qr.downloadPng")}</Button>
          </div>
          {can("equipment.manage") && (
            equipment.archived_at
              ? <p className="text-sm text-ink-2">{t("qr.archived")}</p>
              : <Button variant="ghost" onClick={() => { regenerate.reset(); setConfirming(true); }}>
                  <span aria-hidden>↻</span> {t("qr.regenerate")}
                </Button>
          )}
        </div>
      </div>
      <ConfirmDialog open={confirming} danger title={t("qr.regenerateTitle")} body={t("qr.regenerateBody")}
        confirmLabel={t("qr.regenerate")} busy={regenerate.isPending}
        error={regenerate.error ? errorMessage(regenerate.error) : null} onClose={() => setConfirming(false)}
        onConfirm={() => regenerate.mutate("qr/regenerate", {
          onSuccess: () => {
            toast(t("qr.regenerated"));
            setConfirming(false);
          },
        })} />
    </Card>
  );
}
