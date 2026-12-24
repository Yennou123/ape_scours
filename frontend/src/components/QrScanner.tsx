import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

interface DetectedBarcode {
  rawValue?: string;
}

interface BarcodeDetectorLike {
  detect(source: CanvasImageSource): Promise<DetectedBarcode[]>;
}

type BarcodeDetectorConstructor = new (options?: {
  formats?: string[];
}) => BarcodeDetectorLike;

function detectorConstructor(): BarcodeDetectorConstructor | null {
  if (typeof window === "undefined") {
    return null;
  }
  const candidate = (window as unknown as { BarcodeDetector?: unknown })
    .BarcodeDetector;
  return typeof candidate === "function"
    ? (candidate as BarcodeDetectorConstructor)
    : null;
}

function cameraAvailable(): boolean {
  return (
    typeof navigator !== "undefined" &&
    typeof navigator.mediaDevices?.getUserMedia === "function"
  );
}

function stopStream(stream: MediaStream | null): void {
  stream?.getTracks().forEach((track) => track.stop());
}

type ScannerStatus =
  | "starting"
  | "scanning"
  | "unsupported"
  | "unavailable"
  | "error";

const STATUS_KEYS: Record<Exclude<ScannerStatus, "starting" | "scanning">, string> =
  {
    unsupported: "doctor.share.scanUnsupported",
    unavailable: "doctor.share.scanUnavailable",
    error: "doctor.share.scanError",
  };

interface QrScannerProps {
  onDetected: (code: string) => void;
  onCancel: () => void;
}

export default function QrScanner({ onDetected, onCancel }: QrScannerProps) {
  const { t } = useTranslation();
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const timerRef = useRef<number | null>(null);
  const onDetectedRef = useRef(onDetected);
  const [status, setStatus] = useState<ScannerStatus>("starting");

  useEffect(() => {
    onDetectedRef.current = onDetected;
  }, [onDetected]);

  useEffect(() => {
    let cancelled = false;
    const clearTimer = () => {
      if (timerRef.current !== null) {
        window.clearTimeout(timerRef.current);
        timerRef.current = null;
      }
    };
    const releaseCamera = () => {
      stopStream(streamRef.current);
      streamRef.current = null;
      const video = videoRef.current;
      if (video) {
        video.srcObject = null;
      }
    };

    const start = async () => {
      const Detector = detectorConstructor();
      if (!Detector || !cameraAvailable()) {
        if (!cancelled) {
          setStatus("unsupported");
        }
        return;
      }
      let detector: BarcodeDetectorLike;
      try {
        detector = new Detector({ formats: ["qr_code"] });
      } catch {
        if (!cancelled) {
          setStatus("unsupported");
        }
        return;
      }
      let stream: MediaStream;
      try {
        stream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: "environment" },
          audio: false,
        });
      } catch {
        if (!cancelled) {
          setStatus("unavailable");
        }
        return;
      }
      if (cancelled) {
        stopStream(stream);
        return;
      }
      streamRef.current = stream;
      const video = videoRef.current;
      if (video) {
        video.srcObject = stream;
        try {
          await video.play();
        } catch {
          // Detection can still read frames even when play() is rejected.
        }
      }
      if (cancelled || !video) {
        return;
      }
      setStatus("scanning");
      const scan = async () => {
        if (cancelled) {
          return;
        }
        if (video.readyState >= 2) {
          try {
            const results = await detector.detect(video);
            const value = results
              .map((item) => (item.rawValue ?? "").trim())
              .find(Boolean);
            if (value) {
              releaseCamera();
              onDetectedRef.current(value);
              return;
            }
          } catch {
            if (!cancelled) {
              releaseCamera();
              setStatus("error");
            }
            return;
          }
        }
        if (!cancelled) {
          timerRef.current = window.setTimeout(() => void scan(), 250);
        }
      };
      void scan();
    };

    void start();
    return () => {
      cancelled = true;
      clearTimer();
      releaseCamera();
    };
  }, []);

  const showPreview = status === "starting" || status === "scanning";
  return (
    <div className="scanner">
      <p className="muted">{t("doctor.share.scanHint")}</p>
      {showPreview ? (
        <video
          ref={videoRef}
          muted
          playsInline
          aria-label={t("doctor.share.scanVideo")}
        />
      ) : null}
      {status === "unsupported" ||
      status === "unavailable" ||
      status === "error" ? (
        <p className="banner error" role="alert">
          {t(STATUS_KEYS[status])}
        </p>
      ) : null}
      <button type="button" className="secondary" onClick={onCancel}>
        {t("doctor.share.scanCancel")}
      </button>
    </div>
  );
}
