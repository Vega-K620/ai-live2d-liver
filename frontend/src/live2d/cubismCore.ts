/**
 * Loader & Cubism Core 6.0.x compatibility layer for Live2D Cubism SDK Core.
 *
 * Workspace `cubism/live2dcubismcore.min.js` is Cubism Core 6.0.1:
 *  1) Its Emscripten runtime initializes asynchronously after script load.
 *  2) `drawables.renderOrders` was relocated to `model.renderOrders`.
 *
 * This module dynamically loads the script, waits for WASM readiness, and
 * shims `Model.fromMoc` so Cubism 4 framework renderers (`pixi-live2d-display`)
 * read `drawables.renderOrders` seamlessly for models with zero offscreens.
 */

interface CubismCoreModelLike {
  renderOrders?: Int32Array;
  drawables?: {
    renderOrders?: Int32Array;
  };
}

interface Live2DCubismCoreGlobal {
  Version?: {
    csmGetVersion?: () => number;
  };
  Model?: {
    fromMoc: (moc: unknown) => CubismCoreModelLike | null;
    __agyPatchedRenderOrders?: boolean;
  };
}

declare global {
  interface Window {
    Live2DCubismCore?: Live2DCubismCoreGlobal;
  }
}

let readyPromise: Promise<number> | null = null;

function loadScriptOnce(src: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const existing = document.querySelector<HTMLScriptElement>(`script[data-cubism-core="true"]`);
    if (existing) {
      if (window.Live2DCubismCore) {
        resolve();
        return;
      }
      existing.addEventListener('load', () => resolve(), { once: true });
      existing.addEventListener('error', () => reject(new Error(`Failed to load ${src}`)), { once: true });
      return;
    }

    const script = document.createElement('script');
    script.src = src;
    script.async = true;
    script.dataset.cubismCore = 'true';
    script.onload = () => resolve();
    script.onerror = () => reject(new Error(`Failed to load Cubism Core script from ${src}`));
    document.head.appendChild(script);
  });
}

function waitForCoreWasmReady(timeoutMs = 10000): Promise<number> {
  const startedAt = performance.now();
  return new Promise((resolve, reject) => {
    const probe = () => {
      const core = window.Live2DCubismCore;
      if (core?.Version?.csmGetVersion) {
        try {
          const ver = core.Version.csmGetVersion();
          if (typeof ver === 'number' && ver > 0) {
            resolve(ver);
            return;
          }
        } catch {
          // WASM runtime still initializing
        }
      }
      if (performance.now() - startedAt > timeoutMs) {
        reject(new Error('Timed out waiting for Live2DCubismCore WASM initialization.'));
        return;
      }
      window.setTimeout(probe, 20);
    };
    probe();
  });
}

function applyCubism6RenderOrdersShim(): void {
  const core = window.Live2DCubismCore;
  if (!core?.Model || core.Model.__agyPatchedRenderOrders) {
    return;
  }

  const originalFromMoc = core.Model.fromMoc.bind(core.Model);
  core.Model.fromMoc = (moc: unknown) => {
    const model = originalFromMoc(moc);
    if (model && model.drawables && !('renderOrders' in model.drawables) && model.renderOrders) {
      Object.defineProperty(model.drawables, 'renderOrders', {
        get: () => model.renderOrders,
        enumerable: true,
        configurable: true,
      });
    }
    return model;
  };
  core.Model.__agyPatchedRenderOrders = true;
}

export function ensureCubismCoreReady(
  coreUrl = '/static/cubism/live2dcubismcore.min.js',
): Promise<number> {
  if (!readyPromise) {
    readyPromise = (async () => {
      await loadScriptOnce(coreUrl);
      const version = await waitForCoreWasmReady();
      applyCubism6RenderOrdersShim();
      return version;
    })().catch((err) => {
      readyPromise = null;
      throw err;
    });
  }
  return readyPromise;
}
