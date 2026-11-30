import { getVersion } from "@tauri-apps/api/app";
import { invoke } from "@tauri-apps/api/core";
import { relaunch } from "@tauri-apps/plugin-process";
import { check, type Update } from "@tauri-apps/plugin-updater";

let cachedPendingUpdate: Update | null = null;
let cachedDownloadedVersion: string | null = null;
let inFlightDownload: Promise<{ ok: boolean; version?: string; error?: string }> | null = null;
const downloadProgressListeners = new Set<(pct: number) => void>();

function releaseUpdateHandle(target: Update | null): void {
  if (!target) return;
  try {
    void target.close();
  } catch {
    // Ignore cleanup errors on already-closed update resources
  }
}

export function getDownloadedAppUpdateVersion(): string | null {
  return cachedDownloadedVersion;
}

export async function getInstalledAppVersion(): Promise<string> {
  try {
    return await getVersion();
  } catch {
    return "0.5.5";
  }
}

export async function checkForAppUpdate(): Promise<{
  currentVersion: string;
  availableVersion: string | null;
  downloadedVersion: string | null;
  notes: string;
  error?: string;
}> {
  const currentVersion = await getInstalledAppVersion();
  try {
    const update = await check();
    if (update) {
      if (
        cachedPendingUpdate &&
        cachedPendingUpdate.version === update.version &&
        (cachedDownloadedVersion === update.version || inFlightDownload !== null)
      ) {
        releaseUpdateHandle(update);
        return {
          currentVersion: cachedPendingUpdate.currentVersion || currentVersion,
          availableVersion: cachedPendingUpdate.version,
          downloadedVersion: cachedDownloadedVersion,
          notes: cachedPendingUpdate.body ?? "",
        };
      }
      if (inFlightDownload === null) {
        if (cachedPendingUpdate && cachedPendingUpdate !== update) {
          releaseUpdateHandle(cachedPendingUpdate);
        }
        cachedPendingUpdate = update;
        cachedDownloadedVersion = null;
      } else {
        releaseUpdateHandle(update);
      }
      return {
        currentVersion: cachedPendingUpdate?.currentVersion || update.currentVersion || currentVersion,
        availableVersion: cachedPendingUpdate?.version || update.version,
        downloadedVersion: cachedDownloadedVersion,
        notes: cachedPendingUpdate?.body ?? update.body ?? "",
      };
    }
    if (inFlightDownload === null) {
      releaseUpdateHandle(cachedPendingUpdate);
      cachedPendingUpdate = null;
      cachedDownloadedVersion = null;
    }
    return {
      currentVersion,
      availableVersion: null,
      downloadedVersion: null,
      notes: "",
    };
  } catch (err) {
    return {
      currentVersion,
      availableVersion: null,
      downloadedVersion: cachedDownloadedVersion,
      notes: "",
      error: err instanceof Error ? err.message : String(err),
    };
  }
}

export async function downloadPendingAppUpdate(
  onProgress?: (pct: number) => void
): Promise<{ ok: boolean; version?: string; error?: string }> {
  if (onProgress) {
    downloadProgressListeners.add(onProgress);
  }
  try {
    if (inFlightDownload) {
      return await inFlightDownload;
    }

    const emitProgress = (pct: number) => {
      for (const cb of downloadProgressListeners) {
        try {
          cb(pct);
        } catch {
          // Ignore progress listener errors
        }
      }
    };

    inFlightDownload = (async () => {
      try {
        const update = cachedPendingUpdate ?? (await check());
        if (!update) {
          return { ok: false, error: "No update available." };
        }
        cachedPendingUpdate = update;

        if (cachedDownloadedVersion === update.version) {
          emitProgress(100);
          return { ok: true, version: update.version };
        }

        let downloaded = 0;
        let total = 0;

        // Finish downloading before stopping the sidecar and running install() so
        // background Python processes never hold file locks on Windows installers.
        await update.download((ev) => {
          if (ev.event === "Started") {
            total = Number(ev.data.contentLength ?? 0);
            emitProgress(0);
          } else if (ev.event === "Progress") {
            downloaded += Number(ev.data.chunkLength ?? 0);
            if (total > 0) {
              emitProgress(Math.min(99, Math.round((100 * downloaded) / total)));
            }
          } else if (ev.event === "Finished") {
            emitProgress(100);
          }
        });

        cachedDownloadedVersion = update.version;
        emitProgress(100);
        return { ok: true, version: update.version };
      } catch (err) {
        cachedDownloadedVersion = null;
        return {
          ok: false,
          error: err instanceof Error ? err.message : String(err),
        };
      }
    })();

    try {
      return await inFlightDownload;
    } finally {
      inFlightDownload = null;
    }
  } finally {
    if (onProgress) {
      downloadProgressListeners.delete(onProgress);
    }
  }
}

export async function downloadAndInstallAppUpdate(
  onProgress: (pct: number) => void
): Promise<{ ok: boolean; error?: string }> {
  try {
    const dl = await downloadPendingAppUpdate(onProgress);
    if (!dl.ok || !cachedPendingUpdate) {
      return { ok: false, error: dl.error ?? "No update available." };
    }
    const update = cachedPendingUpdate;

    onProgress(100);
    try {
      await invoke("prepare_for_update");
    } catch {
      // Non-fatal if sidecar is already stopped
    }

    await update.install();
    cachedPendingUpdate = null;
    cachedDownloadedVersion = null;
    await relaunch();
    return { ok: true };
  } catch (err) {
    cachedDownloadedVersion = null;
    return {
      ok: false,
      error: err instanceof Error ? err.message : String(err),
    };
  }
}
