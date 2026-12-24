#!/usr/bin/env node
/**
 * IO-CAM çapraz platform başlatıcı (Windows / macOS / Linux).
 * ``npm run dev`` bash/WSL gerektirmeden Next.js + runtime açar.
 *
 *   node scripts/start.mjs [--dev] [--no-install] [--mock] [--install]
 */
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, openSync, readFileSync, writeFileSync } from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, "..");
const RUNTIME_DIR = path.join(ROOT, "io-cam-runtime");
const LOG_DIR = path.join(ROOT, ".logs");
const IS_WIN = process.platform === "win32";

const RUNTIME_PORT = Number(process.env.RUNTIME_PORT || 8000);
const FRONTEND_PORT = Number(process.env.FRONTEND_PORT || 9002);
const RUNTIME_URL = `http://127.0.0.1:${RUNTIME_PORT}`;

const argv = new Set(process.argv.slice(2));
const MOCK = argv.has("--mock");
const DEV = argv.has("--dev");
const INSTALL_ONLY = argv.has("--install");
const SKIP_INSTALL = argv.has("--no-install");
const SKIP_RUNTIME = argv.has("--skip-runtime");
const SKIP_FRONTEND = argv.has("--skip-frontend");

if (argv.has("--help") || argv.has("-h")) {
  console.log(`IO-CAM başlatıcı

  node scripts/start.mjs [seçenekler]
  --mock --dev --install --no-install --skip-runtime --skip-frontend

  http://localhost:${FRONTEND_PORT}/
  http://localhost:${FRONTEND_PORT}/production
  ${RUNTIME_URL}/health`);
  process.exit(0);
}

const children = [];

function log(msg) {
  console.log(`\x1b[1;36m▶\x1b[0m ${msg}`);
}
function ok(msg) {
  console.log(`\x1b[1;32m✓\x1b[0m ${msg}`);
}
function warn(msg) {
  console.log(`\x1b[1;33m!\x1b[0m ${msg}`);
}
function die(msg) {
  console.error(`\x1b[1;31m✗\x1b[0m ${msg}`);
  process.exit(1);
}

const PY_VERSION_PROBE =
  "import sys; raise SystemExit(0 if (3, 11) <= sys.version_info[:2] < (3, 14) else 1)";

function findPython() {
  // torch / MLX tekerlekleri 3.14'ü henüz kapsamıyor.
  // Windows: önce py -3.11/-3.12 (Store stub "python" ve yanlış varsayılanı atla).
  const probes = IS_WIN
    ? [
        ["py", ["-3.11"]],
        ["py", ["-3.12"]],
        ["py", ["-3.13"]],
        ["python", []],
        ["python3.12", []],
        ["python3.13", []],
        ["python3.11", []],
      ]
    : [
        ["python3.12", []],
        ["python3.13", []],
        ["python3.11", []],
        ["python3", []],
        ["python", []],
      ];
  const exeProbe =
    "import sys; print(sys.executable) if (3, 11) <= sys.version_info[:2] < (3, 14) else (_ for _ in ()).throw(SystemExit(1))";
  for (const [cmd, prefix] of probes) {
    // shell: false — Windows'ta cmd, koddaki "<" karakterini yönlendirme sanıp sorguyu bozar.
    const r = spawnSync(cmd, [...prefix, "-c", exeProbe], {
      encoding: "utf8",
      shell: false,
    });
    if (r.status === 0) {
      const exe = String(r.stdout || "").trim().split(/\r?\n/).filter(Boolean).pop();
      if (exe) return exe;
    }
  }
  return null;
}

function venvPythonPath() {
  return IS_WIN
    ? path.join(RUNTIME_DIR, ".venv", "Scripts", "python.exe")
    : path.join(RUNTIME_DIR, ".venv", "bin", "python");
}

function ensureVenv(systemPython) {
  const vp = venvPythonPath();
  let recreate = !existsSync(vp);
  if (!recreate) {
    const r = spawnSync(vp, ["-c", PY_VERSION_PROBE], { encoding: "utf8", shell: false });
    recreate = r.status !== 0;
  }
  if (recreate) {
    runSync(systemPython, ["-m", "venv", path.join(RUNTIME_DIR, ".venv")], {
      cwd: ROOT,
    });
    ok(`venv: ${path.join(RUNTIME_DIR, ".venv")}`);
  }
  return vp;
}

function ensureEnvLocal() {
  // Tek .env — frontend + runtime aynı dosyayı okur (io-cam-runtime/app/config/settings.py).
  const p = path.join(ROOT, ".env");
  const example = path.join(ROOT, ".env.example");
  if (!existsSync(p)) {
    if (existsSync(example)) {
      writeFileSync(p, readFileSync(example, "utf8"), "utf8");
    } else {
      writeFileSync(
        p,
        [
          `# Tek .env — frontend + runtime`,
          `NEXT_PUBLIC_RUNTIME_URL=${RUNTIME_URL}`,
          `IO_CAM_MOCK_HARDWARE=0`,
          `IO_CAM_CORS_ORIGINS=http://localhost:${FRONTEND_PORT},http://127.0.0.1:${FRONTEND_PORT}`,
          `IO_CAM_VLM_PROMPT=stone`,
          `IO_CAM_VLM_MAX_STONES=10`,
          `# 0.6B: tiiuae/Falcon-Perception  |  0.3B: tiiuae/Falcon-Perception-300M`,
          `IO_CAM_VLM_MODEL=tiiuae/Falcon-Perception`,
          "",
        ].join("\n"),
        "utf8",
      );
    }
    ok(".env oluşturuldu");
  }
}

function runSync(cmd, args, opts = {}) {
  const r = spawnSync(cmd, args, {
    stdio: "inherit",
    shell: IS_WIN,
    cwd: opts.cwd || ROOT,
    env: { ...process.env, ...opts.env },
  });
  if (r.status !== 0) die(`${cmd} ${args.join(" ")} başarısız (code ${r.status})`);
}

/** Shell'de kalmış IO_CAM_* değerleri .env'i ezer — spawn öncesi temizle. */
function envWithoutStaleIoCam(extra = {}) {
  const env = { ...process.env };
  for (const key of Object.keys(env)) {
    if (key.startsWith("IO_CAM_")) delete env[key];
  }
  return { ...env, ...extra };
}

function startLogged(cmd, args, logFile, opts = {}) {
  mkdirSync(LOG_DIR, { recursive: true });
  const fd = openSync(logFile, "a");
  const child = spawn(cmd, args, {
    cwd: opts.cwd || ROOT,
    env: envWithoutStaleIoCam(opts.env || {}),
    shell: IS_WIN,
    stdio: ["ignore", fd, fd],
    detached: false,
  });
  children.push(child);
  child.on("exit", (code) => {
    warn(`${cmd} çıktı (code=${code}) — log: ${logFile}`);
  });
  return child;
}

function waitHealth(timeoutSec = 45) {
  return new Promise((resolve, reject) => {
    const deadline = Date.now() + timeoutSec * 1000;
    const tick = () => {
      const req = http.get(`${RUNTIME_URL}/health`, (res) => {
        res.resume();
        if (res.statusCode && res.statusCode < 500) {
          ok(`Runtime hazır (${RUNTIME_URL}/health)`);
          resolve();
          return;
        }
        retry();
      });
      req.on("error", retry);
      req.setTimeout(1500, () => {
        req.destroy();
        retry();
      });
    };
    const retry = () => {
      if (Date.now() > deadline) {
        reject(new Error(`Runtime ${RUNTIME_URL} yanıt vermedi (${timeoutSec}s)`));
        return;
      }
      setTimeout(tick, 1000);
    };
    tick();
  });
}

function verifyRuntimeDeps(python) {
  log("Runtime bağımlılık doğrulama…");
  const script = `
import platform, sys
errors, warns = [], []
darwin_arm = platform.system() == "Darwin" and platform.machine() == "arm64"
if darwin_arm:
    try:
        from falcon_perception.mlx.batch_inference import BatchInferenceEngine  # noqa: F401
    except Exception as e:
        errors.append(f"falcon-perception MLX / BatchInferenceEngine: {e}")
else:
    try:
        import falcon_perception  # noqa: F401
        from falcon_perception.paged_inference import PagedInferenceEngine  # noqa: F401
    except Exception as e:
        errors.append(f"falcon-perception / PagedInferenceEngine: {e}")
    try:
        import torch
        if not torch.cuda.is_available():
            warns.append(f"torch CUDA yok (torch={torch.__version__}) — VLM worker error'a düşer")
    except Exception as e:
        errors.append(f"torch: {e}")
try:
    import onnxruntime as ort
    providers = ort.get_available_providers()
    if darwin_arm:
        if "CPUExecutionProvider" not in providers:
            errors.append(f"CPUExecutionProvider yok ({providers})")
    else:
        if ort.__version__ != "1.20.2":
            errors.append(
                f"onnxruntime-gpu sürümü {ort.__version__} — beklenen 1.20.2 "
                "(1.27+ CUDA 13 ister; PyTorch CUDA 12 ile uyumsuz)"
            )
        if "CUDAExecutionProvider" not in providers:
            warns.append(f"CUDAExecutionProvider yok ({providers}) — orientation CPU'da kalır")
except Exception as e:
    errors.append(f"onnxruntime: {e}")
for w in warns:
    print(f"WARN: {w}", flush=True)
if errors:
    for e in errors:
        print(f"ERROR: {e}", flush=True)
    sys.exit(1)
if darwin_arm:
    print(
        "OK: falcon-perception MLX BatchInferenceEngine, "
        f"onnxruntime={__import__('onnxruntime').__version__} (CPU)",
        flush=True,
    )
else:
    print(
        "OK: falcon-perception, PagedInferenceEngine, "
        f"onnxruntime={__import__('onnxruntime').__version__}, "
        f"torch={__import__('torch').__version__}, "
        f"cuda={__import__('torch').cuda.is_available()}",
        flush=True,
    )
`;
  // shell: false — çok satırlı kod ve boşluklu yol cmd üzerinden bozulur.
  const r = spawnSync(python, ["-c", script], {
    encoding: "utf8",
    shell: false,
    cwd: RUNTIME_DIR,
  });
  if (r.stdout) process.stdout.write(r.stdout);
  if (r.stderr) process.stderr.write(r.stderr);
  if (r.status !== 0) {
    die("Runtime bağımlılık doğrulama başarısız — pip install / CUDA kurulumunu kontrol et");
  }
  ok("Runtime bağımlılıkları doğrulandı");
}

function installAll(python) {
  if (SKIP_INSTALL) {
    warn("Kurulum atlandı (--no-install)");
    const vp = venvPythonPath();
    return existsSync(vp) ? vp : python;
  }
  log("Frontend bağımlılıkları (npm install)…");
  runSync(IS_WIN ? "npm.cmd" : "npm", ["install"], { cwd: ROOT });
  const venvPy = ensureVenv(python);
  log("Runtime bağımlılıkları (pip install -e .[dev])…");
  runSync(venvPy, ["-m", "pip", "install", "-U", "pip", "wheel"], {
    cwd: RUNTIME_DIR,
  });
  // Path+[dev] — Windows shell'de ``.[dev]`` köşeli parantez sorununu önler
  runSync(venvPy, ["-m", "pip", "install", "-e", `${RUNTIME_DIR}[dev]`], {
    cwd: ROOT,
  });
  // macOS'ta onnxruntime-gpu wheel yok; CPU onnxruntime pyproject'ten gelir.
  if (process.platform !== "darwin") {
    runSync(
      venvPy,
      ["-m", "pip", "install", "--force-reinstall", "--no-deps", "onnxruntime-gpu==1.20.2"],
      { cwd: RUNTIME_DIR },
    );
  }
  ok("Bağımlılıklar hazır");
  verifyRuntimeDeps(venvPy);
  return venvPy;
}

function cleanup() {
  for (const c of children) {
    try {
      if (!c.killed) {
        if (IS_WIN) {
          spawnSync("taskkill", ["/pid", String(c.pid), "/T", "/F"], {
            stdio: "ignore",
          });
        } else {
          c.kill("SIGTERM");
        }
      }
    } catch {
      /* ignore */
    }
  }
}

async function main() {
  log("IO-CAM başlatıcı (Node)");
  ensureEnvLocal();

  const systemPython = findPython();
  if (!systemPython) die("Python 3.11–3.13 bulunamadı (3.14 henüz desteklenmiyor)");

  const python = installAll(systemPython);
  if (INSTALL_ONLY) {
    ok("Kurulum tamam (--install)");
    return;
  }

  process.on("SIGINT", () => {
    cleanup();
    process.exit(0);
  });
  process.on("SIGTERM", () => {
    cleanup();
    process.exit(0);
  });

  if (!SKIP_RUNTIME) {
    const runtimeLog = path.join(LOG_DIR, "runtime.log");
    const env = {
      PYTHONUNBUFFERED: "1",
      IO_CAM_CORS_ORIGINS: `http://localhost:${FRONTEND_PORT},http://127.0.0.1:${FRONTEND_PORT}`,
    };
    if (MOCK) {
      env.IO_CAM_MOCK_HARDWARE = "1";
      warn("Mock hardware açık");
    } else {
      // Process'te kalmış eski mock bayrağını temizle
      delete process.env.IO_CAM_MOCK_HARDWARE;
    }

    const uArgs = [
      "-m",
      "uvicorn",
      "app.main:app",
      "--host",
      "0.0.0.0",
      "--port",
      String(RUNTIME_PORT),
    ];
    if (DEV) {
      // Açık kamera WebSocket'leri kapanmayı bekletmesin; yoksa reload takılır.
      uArgs.push("--reload", "--timeout-graceful-shutdown", "3");
      warn("Dev mode: uvicorn --reload");
    }

    log(`Runtime başlatılıyor (port ${RUNTIME_PORT})…`);
    startLogged(python, uArgs, runtimeLog, { cwd: RUNTIME_DIR, env });
    try {
      await waitHealth(60);
    } catch (e) {
      die(String(e.message || e));
    }
  }

  if (!SKIP_FRONTEND) {
    const frontendLog = path.join(LOG_DIR, "frontend.log");
    log(`Next.js başlatılıyor (port ${FRONTEND_PORT})…`);
    startLogged(
      IS_WIN ? "npm.cmd" : "npm",
      ["run", "dev:next"],
      frontendLog,
      {
        cwd: ROOT,
        env: { NEXT_PUBLIC_RUNTIME_URL: RUNTIME_URL },
      },
    );
  }

  console.log(`
╔══════════════════════════════════════════════════════════╗
║  IO-CAM çalışıyor                                        ║
╠══════════════════════════════════════════════════════════╣
║  Planlama:     http://localhost:${FRONTEND_PORT}/              ║
║  Üretim:       http://localhost:${FRONTEND_PORT}/production    ║
║  Runtime API:  ${RUNTIME_URL}                   ║
║  Loglar:       ${LOG_DIR}${IS_WIN ? "\\" : "/"}                          ║
╚══════════════════════════════════════════════════════════╝

Durdurmak için Ctrl+C
`);

  // Keep alive while children run
  await new Promise(() => {});
}

main().catch((e) => {
  cleanup();
  die(String(e.stack || e));
});
