import type { AppState } from "./types";

export type BackendCommand =
  | "get_state"
  | "save_settings"
  | "delete_all_data"
  | "add_manual_run"
  | "mark_workout_completed"
  | "import_health_export";

const API_BASE = "http://127.0.0.1:8765";

interface BackendError {
  error: string;
}

export type UploadPhase = "uploading" | "processing";

export interface UploadProgress {
  phase: UploadPhase;
  percent: number | null;
}

function isBackendError(payload: unknown): payload is BackendError {
  return Boolean(
    payload &&
      typeof payload === "object" &&
      "error" in payload &&
      typeof (payload as BackendError).error === "string",
  );
}

async function readAppStateResponse(response: Response): Promise<AppState> {
  return parseAppStatePayload((await response.json()) as AppState | BackendError, response.ok, response.status);
}

function parseAppStatePayload(
  payload: AppState | BackendError,
  ok: boolean,
  status: number,
): AppState {
  if (!ok || isBackendError(payload)) {
    throw new Error(
      isBackendError(payload) ? payload.error : `Backend request failed with ${status}`,
    );
  }
  return payload;
}

export async function backend<TPayload extends Record<string, unknown> = Record<string, never>>(
  command: BackendCommand,
  payload?: TPayload,
): Promise<AppState> {
  const response = await fetch(`${API_BASE}/api/backend`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      command,
      payload: payload ?? {},
    }),
  });

  return readAppStateResponse(response);
}

export async function uploadAppleHealthExport(
  file: File,
  onProgress?: (progress: UploadProgress) => void,
): Promise<AppState> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open(
      "POST",
      `${API_BASE}/api/upload_health_export?filename=${encodeURIComponent(file.name)}`,
    );
    request.setRequestHeader("Content-Type", "application/octet-stream");

    request.upload.addEventListener("progress", (event) => {
      if (!event.lengthComputable) {
        onProgress?.({ phase: "uploading", percent: null });
        return;
      }
      onProgress?.({
        phase: "uploading",
        percent: Math.round((event.loaded / event.total) * 100),
      });
    });

    request.upload.addEventListener("load", () => {
      onProgress?.({ phase: "processing", percent: 100 });
    });

    request.addEventListener("load", () => {
      try {
        const payload = JSON.parse(request.responseText || "{}") as AppState | BackendError;
        resolve(parseAppStatePayload(payload, request.status >= 200 && request.status < 300, request.status));
      } catch (caught) {
        reject(caught instanceof Error ? caught : new Error(String(caught)));
      }
    });

    request.addEventListener("error", () => {
      reject(new Error("Upload failed before the backend could process the file."));
    });
    request.addEventListener("abort", () => {
      reject(new Error("Upload was cancelled."));
    });

    onProgress?.({ phase: "uploading", percent: 0 });
    request.send(file);
  });
}

