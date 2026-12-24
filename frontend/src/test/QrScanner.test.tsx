import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import QrScanner from "../components/QrScanner";
import i18n from "../i18n";

const originalReadyState = Object.getOwnPropertyDescriptor(
  HTMLVideoElement.prototype,
  "readyState",
);
const originalPlay = HTMLVideoElement.prototype.play;
const originalMediaDevices = Object.getOwnPropertyDescriptor(
  navigator,
  "mediaDevices",
);
const originalBarcodeDetector = Object.getOwnPropertyDescriptor(
  window,
  "BarcodeDetector",
);

function fakeStream(stop: ReturnType<typeof vi.fn>): MediaStream {
  return {
    getTracks: () => [{ stop }],
  } as unknown as MediaStream;
}

function setMediaDevices(getUserMedia: () => Promise<MediaStream>): void {
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: { getUserMedia },
  });
}

function setDetector(detector: unknown): void {
  Object.defineProperty(window, "BarcodeDetector", {
    configurable: true,
    value: detector,
  });
}

class FakeDetector {
  detect = vi.fn(async () => [{ rawValue: "ABCD-EFGH-IJKL" }]);
}

describe("QR scanner", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("fr");
    Object.defineProperty(HTMLVideoElement.prototype, "readyState", {
      configurable: true,
      get: () => 4,
    });
    HTMLVideoElement.prototype.play = vi.fn(async () => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
    if (originalReadyState) {
      Object.defineProperty(
        HTMLVideoElement.prototype,
        "readyState",
        originalReadyState,
      );
    }
    HTMLVideoElement.prototype.play = originalPlay;
    if (originalMediaDevices) {
      Object.defineProperty(navigator, "mediaDevices", originalMediaDevices);
    } else {
      delete (navigator as unknown as { mediaDevices?: unknown }).mediaDevices;
    }
    if (originalBarcodeDetector) {
      Object.defineProperty(window, "BarcodeDetector", originalBarcodeDetector);
    } else {
      delete (window as unknown as { BarcodeDetector?: unknown })
        .BarcodeDetector;
    }
  });

  it("decodes a QR code, stops the camera and reports the value", async () => {
    const stop = vi.fn();
    const getUserMedia = vi.fn(async () => fakeStream(stop));
    setMediaDevices(getUserMedia);
    setDetector(FakeDetector);
    const onDetected = vi.fn();

    render(<QrScanner onDetected={onDetected} onCancel={() => {}} />);

    await waitFor(() =>
      expect(onDetected).toHaveBeenCalledWith("ABCD-EFGH-IJKL"),
    );
    expect(getUserMedia).toHaveBeenCalledWith({
      video: { facingMode: "environment" },
      audio: false,
    });
    expect(stop).toHaveBeenCalled();
    expect(
      screen.queryByRole("alert"),
    ).not.toBeInTheDocument();
  });

  it("falls back to manual entry when the browser has no QR detector", async () => {
    const getUserMedia = vi.fn(async () => fakeStream(vi.fn()));
    setMediaDevices(getUserMedia);
    setDetector(undefined);

    render(<QrScanner onDetected={() => {}} onCancel={() => {}} />);

    expect(
      await screen.findByText(i18n.t("doctor.share.scanUnsupported")),
    ).toBeInTheDocument();
    expect(getUserMedia).not.toHaveBeenCalled();
  });

  it("reports an unavailable camera when access is refused", async () => {
    const getUserMedia = vi.fn(async () => {
      throw new Error("fictitious denial");
    });
    setMediaDevices(getUserMedia);
    setDetector(FakeDetector);

    render(<QrScanner onDetected={() => {}} onCancel={() => {}} />);

    expect(
      await screen.findByText(i18n.t("doctor.share.scanUnavailable")),
    ).toBeInTheDocument();
  });

  it("reports a decoding error and releases the camera", async () => {
    const stop = vi.fn();
    setMediaDevices(vi.fn(async () => fakeStream(stop)));
    setDetector(
      class FailingDetector {
        detect = vi.fn(async () => {
          throw new Error("fictitious decode failure");
        });
      },
    );

    render(<QrScanner onDetected={() => {}} onCancel={() => {}} />);

    expect(
      await screen.findByText(i18n.t("doctor.share.scanError")),
    ).toBeInTheDocument();
    expect(stop).toHaveBeenCalled();
  });

  it("stops the camera tracks when the scanner is unmounted", async () => {
    const stop = vi.fn();
    const getUserMedia = vi.fn(async () => fakeStream(stop));
    setMediaDevices(getUserMedia);
    setDetector(
      class EmptyDetector {
        detect = vi.fn(async () => []);
      },
    );

    const { unmount } = render(
      <QrScanner onDetected={() => {}} onCancel={() => {}} />,
    );

    await waitFor(() => expect(getUserMedia).toHaveBeenCalled());
    unmount();

    expect(stop).toHaveBeenCalled();
  });
});
