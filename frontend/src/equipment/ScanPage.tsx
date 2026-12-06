import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { Link, Navigate, useNavigate, useParams } from "react-router";

import { ApiError } from "../api/client";
import { useCompany } from "../company/CompanyContext";
import { Alert, Button, Card, Field, FullPageSpinner, PageHeader } from "../components/ui";
import { errorMessage } from "../i18n";
import { lookupByQr } from "./api";
import { parseQrPayload, type QrTarget } from "./qr";

type CameraState = "idle" | "starting" | "scanning" | "unsupported" | "denied";

interface Detector {
  detect(source: CanvasImageSource): Promise<{ rawValue: string }[]>;
}

/** Native BarcodeDetector where available (Chromium, Android), jsQR otherwise. */
async function makeDecoder(): Promise<(video: HTMLVideoElement, canvas: HTMLCanvasElement) => Promise<string | null>> {
  const Native = (globalThis as { BarcodeDetector?: new (o: { formats: string[] }) => Detector }).BarcodeDetector;
  if (Native) {
    const detector = new Native({ formats: ["qr_code"] });
    return async (video) => (await detector.detect(video))[0]?.rawValue ?? null;
  }
  const { default: jsQR } = await import("jsqr");
  return async (video, canvas) => {
    const width = video.videoWidth;
    const height = video.videoHeight;
    if (!width || !height) return null;
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext("2d", { willReadFrequently: true });
    if (!context) return null;
    context.drawImage(video, 0, 0, width, height);
    return jsQR(context.getImageData(0, 0, width, height).data, width, height)?.data ?? null;
  };
}

function Camera({ onDecoded }: { onDecoded: (text: string) => void }) {
  const { t } = useTranslation();
  const video = useRef<HTMLVideoElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [state, setState] = useState<CameraState>("idle");

  useEffect(() => {
    if (state !== "starting") return;
    let stream: MediaStream | null = null;
    let frame = 0;
    let stopped = false;
    void (async () => {
      if (!navigator.mediaDevices?.getUserMedia) return setState("unsupported");
      try {
        stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
      } catch (err) {
        return setState(err instanceof DOMException && err.name === "NotAllowedError" ? "denied" : "unsupported");
      }
      if (stopped || !video.current) return stream.getTracks().forEach((track) => track.stop());
      video.current.srcObject = stream;
      await video.current.play().catch(() => undefined);
      const decode = await makeDecoder();
      setState("scanning");
      const tick = async () => {
        if (stopped || !video.current || !canvas.current) return;
        const text = await decode(video.current, canvas.current).catch(() => null);
        if (text) {
          stopped = true;
          setState("idle"); // releases the camera; scan again if the code is rejected
          onDecoded(text);
          return;
        }
        frame = window.setTimeout(() => void tick(), 250);
      };
      void tick();
    })();
    return () => {
      stopped = true;
      window.clearTimeout(frame);
      stream?.getTracks().forEach((track) => track.stop()); // camera light goes off
    };
  }, [state === "starting" || state === "scanning"]); // eslint-disable-line react-hooks/exhaustive-deps

  const active = state === "starting" || state === "scanning";
  return (
    <div className="space-y-3">
      <div className={`relative mx-auto aspect-square w-full max-w-sm overflow-hidden rounded-lg bg-black ${active ? "" : "hidden"}`}>
        <video ref={video} muted playsInline className="size-full object-cover" aria-label={t("scan.scanning")} />
        <div aria-hidden className="absolute inset-[15%] rounded-lg border-2 border-white/80" />
      </div>
      <canvas ref={canvas} hidden />
      {state === "scanning" && <p role="status" className="text-center text-sm text-ink-2">{t("scan.scanning")}</p>}
      {state === "starting" && <p role="status" className="text-center text-sm text-ink-2">{t("scan.starting")}</p>}
      {state === "unsupported" && <Alert tone="info">{t("scan.unsupported")}</Alert>}
      {state === "denied" && <Alert>{t("scan.denied")}</Alert>}
      <div className="flex justify-center">
        {active
          ? <Button variant="secondary" onClick={() => setState("idle")}>{t("scan.stop")}</Button>
          : <Button onClick={() => setState("starting")}><span aria-hidden>⌖</span> {t("scan.start")}</Button>}
      </div>
    </div>
  );
}

/** Resolves a target through the API and opens the equipment. Unknown or foreign tokens
 * get the same 404 from the API, so the page reveals nothing about other companies. */
function useResolve() {
  const { company } = useCompany();
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [otherCompany, setOtherCompany] = useState<QrTarget | null>(null);

  async function resolve(raw: string) {
    setError(null);
    setOtherCompany(null);
    const target = parseQrPayload(raw);
    if (!target) return setError("invalid");
    if (target.companyId && target.companyId !== company.id) return setOtherCompany(target);
    setBusy(true);
    try {
      const equipment = await lookupByQr(company.id, target.token);
      navigate(`/c/${company.id}/equipment/${equipment.id}`);
    } catch (err) {
      setError(err instanceof ApiError && err.status === 404 ? "not_found" : errorMessage(err));
    } finally {
      setBusy(false);
    }
  }
  return { resolve, error, busy, otherCompany };
}

export function ScanPage() {
  const { t } = useTranslation();
  const [manual, setManual] = useState("");
  const { resolve, error, busy, otherCompany } = useResolve();

  function submit(event: FormEvent) {
    event.preventDefault();
    void resolve(manual);
  }

  const message = error === "invalid" ? t("scan.invalid") : error === "not_found" ? t("scan.notFound") : error;
  return (
    <div className="mx-auto max-w-xl space-y-4">
      <PageHeader title={t("scan.title")} subtitle={t("scan.subtitle")} />
      <Card>
        <Camera onDecoded={(text) => void resolve(text)} />
      </Card>
      <Card>
        <form onSubmit={submit} className="space-y-3" noValidate>
          <Field label={t("scan.manual")} hint={t("scan.manualHint")} value={manual} maxLength={500}
            onChange={(e) => setManual(e.target.value)} autoComplete="off" spellCheck={false} />
          <Button type="submit" disabled={busy || !manual.trim()}>{busy ? t("scan.looking") : t("scan.lookup")}</Button>
        </form>
      </Card>
      {message && <Alert>{message}</Alert>}
      {otherCompany && (
        <Alert tone="info">
          {t("scan.otherCompany")}{" "}
          <Link className="font-medium underline" to={`/scan/${otherCompany.companyId}/${otherCompany.token}`}>
            {t("scan.openCompany")}
          </Link>
        </Alert>
      )}
    </div>
  );
}

/**
 * Deep link printed in the QR code: /scan/<company>/<token>. The company id in the URL is
 * only a hint: the CompanyLayout this renders in has already verified the membership with
 * the API, and the token is resolved by the API within that company.
 */
export function ScanLinkPage() {
  const { t } = useTranslation();
  const { company } = useCompany();
  const { token = "" } = useParams();
  const target = parseQrPayload(token);
  const lookup = useQuery({
    queryKey: ["equipment", company.id, "by-qr", token],
    queryFn: ({ signal }) => lookupByQr(company.id, token, signal),
    enabled: !!target,
    retry: false,
  });
  if (target && lookup.isPending) return <FullPageSpinner label={t("scan.resolving")} />;
  if (lookup.data) return <Navigate to={`/c/${company.id}/equipment/${lookup.data.id}`} replace />;
  const notFound = !target || (lookup.error instanceof ApiError && lookup.error.status === 404);
  return (
    <div className="mx-auto max-w-xl space-y-4">
      <PageHeader title={t("scan.title")} />
      <Alert>{notFound ? t("scan.notFound") : errorMessage(lookup.error)}</Alert>
      <Link to={`/c/${company.id}/equipment/scan`} className="text-sm text-accent hover:underline">{t("scan.title")}</Link>
    </div>
  );
}
