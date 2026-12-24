'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { useDxf } from '@/contexts/DxfContext';
import { usePickPlace } from '@/contexts/PickPlaceContext';
import { buildPlacementOrders } from '@/operations/placementOrders';
import { placementOrdersToCsv } from '@/operations/csvExport';
import { ordersToRows } from '@/lib/placementCsv';
import { loadPlacementSnapshot, savePlacementSnapshot } from '@/lib/appSessionStore';
import { loadGlueStripSnapshot, syncGlueStripToRuntime } from '@/lib/glueStripSync';
import { loadPlanningBundle, type PlanningBundle } from '@/lib/planningPipeline';
import PlanningSummaryCard from '@/components/production/PlanningSummaryCard';
import {
  connectControlSocket,
  getCalibration,
  getCameraStatus,
  getDefaultRuntimeClientConfig,
  getGlueSheetStatus,
  getJobStatus,
  resetGlueSheet,
  runSnapshotDetect,
  type AiStatus,
  type SnapshotDetectResult,
  uploadJob,
} from '@/lib/runtimeClient';
import type {
  CalibrationSummary,
  ControlCommand,
  DetectedStone,
  GlueSheetStatus,
  JobPhase,
  PlacementCsvRow,
  RuntimeEvent,
} from '@/types/runtime';
import { PHASE_LABELS } from '@/types/runtime';
import JobControlPanel, { StopBar, type Notice } from '@/components/production/JobControlPanel';
import AppHeader, { StatusDot } from '@/components/layout/AppHeader';
import EventLog, { runtimeEventToLogText } from '@/components/production/EventLog';
import CameraDeviceSelector from '@/components/production/CameraDeviceSelector';
import type { CameraSourceConfig } from '@/types/runtime';
import MotionPortSelector from '@/components/production/MotionPortSelector';
import MotionConfigPanel from '@/components/production/MotionConfigPanel';
import PlacementJobTable from '@/components/production/PlacementJobTable';
import GlueSheetStatusPanel from '@/components/production/GlueSheetStatus';
import CalibrationPanel from '@/components/production/CalibrationPanel';
import FabricPanel from '@/components/production/FabricPanel';
import DispenserPanel from '@/components/production/DispenserPanel';
import VisionTunePanel from '@/components/production/VisionTunePanel';
import LiveCameraView from '@/components/production/LiveCameraView';
import { Button } from '@/components/ui/button';
import { Switch } from '@/components/ui/switch';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet';
import { ScanSearch, Settings2 } from 'lucide-react';

/** İşi durdurmayan uyarılar sarı, durduranlar kırmızı görünür. */
function errorNotice(code: string, msg: string): Notice {
  if (code === 'estop') {
    return { tone: 'error', text: 'Acil durdurma yapıldı. Nedenini giderin, sonra makineyi yeniden hazırlayın.' };
  }
  if (code === 'vacuum_sensor_missing') {
    return { tone: 'ask', text: 'Vakum sensörü kapalı: makine taşı tutup tutmadığını anlayamaz, gözünüz üstünde olsun.' };
  }
  if (code === 'fabric_offset_missing') {
    return { tone: 'ask', text: 'Kumaşın yeri girilmemiş: taşlar kayık konabilir. Tasarım ekranında kumaşın kenarını seçin.' };
  }
  return { tone: 'error', text: msg };
}

export default function ProductionPage() {
  const { dxfScene, selectedDxfFile } = useDxf();
  const { stoneTypes, pickPlaceConfig } = usePickPlace();

  const [phase, setPhase] = useState<JobPhase>('idle');
  const [fabricTick, setFabricTick] = useState(0);
  const [guiding, setGuiding] = useState(false);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [secondsPerStone, setSecondsPerStone] = useState<number | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [index, setIndex] = useState(0);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [cameraReady, setCameraReady] = useState(false);
  const [detectedObjects, setDetectedObjects] = useState<DetectedStone[]>([]);
  const [aiSnapshotResult, setAiSnapshotResult] = useState<SnapshotDetectResult | null>(null);
  const [aiLoading, setAiLoading] = useState(false);
  /** VLM: uninitialized → loading → warming_up → ready | error */
  const [aiStatus, setAiStatus] = useState<AiStatus | null>(null);
  /** Seri mod: cevap gelir gelmez yeni kare tespiti. */
  const [serialDetect, setSerialDetect] = useState(false);
  const [detectFps, setDetectFps] = useState<number | null>(null);
  /** Son tek-kare (veya seri) AI tespit süresi — sağ üst HUD. */
  const [detectLatencyMs, setDetectLatencyMs] = useState<number | null>(null);
  const serialDetectRef = useRef(false);
  const detectFpsEmaRef = useRef(0);
  const [csvRows, setCsvRows] = useState<PlacementCsvRow[]>([]);
  const [calSummary, setCalSummary] = useState<CalibrationSummary | null>(null);
  const [glueStatus, setGlueStatus] = useState<GlueSheetStatus | null>(null);
  const [glueLoading, setGlueLoading] = useState(true);
  const [glueError, setGlueError] = useState<string | null>(null);
  const [logEntries, setLogEntries] = useState<{ id: number; ts: Date; text: string }[]>([]);
  const [runtimeOnline, setRuntimeOnline] = useState<boolean | null>(null);
  /** Komutların gittiği kanal; kapalıyken acil durdur dahil hiçbir komut makineye ulaşmaz. */
  const [controlOpen, setControlOpen] = useState<boolean | null>(null);
  const online = controlOpen === null ? null : controlOpen && runtimeOnline !== false;
  // P2-B12: offline guard + exponential backoff. Runtime offline iken
  // 8s interval her seferinde fetch yapar — CPU/network boşa. ``runtimeOnlineRef``
  // ile offline iken early-return; backoff 8s→16s→32s (max 32s).
  const runtimeOnlineRef = useRef<boolean | null>(null);
  const refreshBackoffRef = useRef<number>(8000);
  // Hydration fix: ``typeof window`` SSR/CSR branch'i hydration mismatch yaratır
  // (server null render eder, client bundle render eder → <p> vs <div> farkı).
  // İlk render her zaman null (empty state), mount sonrası useEffect ile yükle.
  const [planningBundle, setPlanningBundle] = useState<PlanningBundle | null>(null);
  const logId = useRef(0);
  const controlRef = useRef<ReturnType<typeof connectControlSocket> | null>(null);

  const appendLog = useCallback((text: string) => {
    setLogEntries((prev) => {
      logId.current += 1;
      return [
        ...prev.slice(-199),
        { id: logId.current, ts: new Date(), text },
      ];
    });
  }, []);

  useEffect(() => {
    getCameraStatus()
      .then((s) => {
        if (s.is_live || s.config) setCameraReady(true);
      })
      .catch(() => {});
  }, []);

  const applySnapshotResult = useCallback(
    (res: SnapshotDetectResult, opts: { quiet: boolean }) => {
      setAiSnapshotResult(res);
      if (res.objects) {
        setDetectedObjects(
          res.objects.map((o) => ({
            id: o.id,
            index: o.index,
            x: o.x,
            y: o.y,
            cx: o.cx,
            cy: o.cy,
            angle: o.angle,
            score: o.score,
            area: o.area ?? 0,
            w: o.w,
            h: o.h,
            bx1: o.bx1,
            by1: o.by1,
            bx2: o.bx2,
            by2: o.by2,
            contour: o.contour ?? null,
            orientation: o.orientation,
            orientation_confidence: o.orientation_confidence,
          })),
        );
      } else {
        setDetectedObjects([]);
      }
      if (opts.quiet) return;
      if (!res.ok && res.error) {
        appendLog(`Tarama hatası: ${res.error}`);
      } else if (res.objects) {
        appendLog(`${res.objects.length} taş bulundu.`);
      }
      if (res.ai_status) {
        setAiStatus(res.ai_status as AiStatus);
      }
    },
    [appendLog],
  );

  const runOneAiSnapshot = useCallback(
    async (opts?: { quiet?: boolean }) => {
      const quiet = opts?.quiet === true;
      setAiLoading(true);
      const t0 = performance.now();
      try {
        const res = await runSnapshotDetect({
          thresh_val: 0,
          invert_threshold: true,
          use_pca_angle: true,
          is_symmetric: true,
          draw: true,
          // Kare Al: tüm taşlar. Pick job ayrı max_stones=1.
          max_stones: 20,
        });
        applySnapshotResult(res, { quiet });
        const elapsedMs = performance.now() - t0;
        setDetectLatencyMs(Math.round(elapsedMs));
        const elapsed = elapsedMs / 1000;
        if (res.ok && elapsed > 0.001) {
          const inst = 1 / elapsed;
          detectFpsEmaRef.current =
            detectFpsEmaRef.current <= 0
              ? inst
              : detectFpsEmaRef.current * 0.7 + inst * 0.3;
          setDetectFps(detectFpsEmaRef.current);
        }
        return res;
      } catch (err) {
        if (!quiet) appendLog(`Taşlar taranamadı: ${err}`);
        throw err;
      } finally {
        setAiLoading(false);
      }
    },
    [appendLog, applySnapshotResult],
  );

  const handleRunAiSnapshot = async () => {
    if (serialDetect) return;
    try {
      await runOneAiSnapshot({ quiet: false });
    } catch {
      // log already handled
    }
  };

  // Seri mod: cevap geldikçe sürekli yeni frame tespiti
  useEffect(() => {
    serialDetectRef.current = serialDetect;
    if (!serialDetect) return;
    let cancelled = false;
    (async () => {
      while (!cancelled && serialDetectRef.current) {
        try {
          await runOneAiSnapshot({ quiet: true });
        } catch {
          await new Promise((r) => setTimeout(r, 400));
        }
        await new Promise((r) => setTimeout(r, 0));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [serialDetect, runOneAiSnapshot]);

  const handleSerialToggle = (on: boolean) => {
    if (on) {
      detectFpsEmaRef.current = 0;
      setDetectFps(null);
      appendLog('Sürekli tarama açıldı');
    } else {
      appendLog('Sürekli tarama kapatıldı');
    }
    setSerialDetect(on);
  };

  const refreshAux = useCallback(async () => {
    setGlueLoading(true);
    try {
      const base = getDefaultRuntimeClientConfig().restBaseUrl;
      const health = await fetch(`${base}/health`);
      const online = health.ok;
      setRuntimeOnline(online);
      runtimeOnlineRef.current = online;
      // P2-B12: online ise backoff'u resetle.
      if (online) refreshBackoffRef.current = 8000;
      if (!online) {
        setGlueError('Makine servisi yanıt vermiyor');
        setGlueStatus(null);
        // P2-B12: exponential backoff 8s→16s→32s (cap).
        refreshBackoffRef.current = Math.min(refreshBackoffRef.current * 2, 32000);
        return;
      }
      try {
        const hj = (await health.json()) as { ai_status?: AiStatus };
        if (hj.ai_status) setAiStatus(hj.ai_status);
      } catch {
        /* ignore */
      }
      const cal = await getCalibration();
      setCalSummary(cal);
      try {
        const glue = await getGlueSheetStatus();
        setGlueStatus(glue);
        setGlueError(null);
      } catch (e) {
        setGlueStatus(null);
        setGlueError(e instanceof Error ? e.message : String(e));
      }
    } catch {
      setRuntimeOnline(false);
      runtimeOnlineRef.current = false;
      setGlueStatus(null);
      setGlueError('Makine servisine bağlanılamadı');
      // P2-B12: backoff artır.
      refreshBackoffRef.current = Math.min(refreshBackoffRef.current * 2, 32000);
    } finally {
      setGlueLoading(false);
    }
  }, []);

  const loadRowsFromScene = useCallback(() => {
    if (!dxfScene) return [];
    const orders = buildPlacementOrders(dxfScene, stoneTypes, pickPlaceConfig);
    return ordersToRows(orders);
  }, [dxfScene, stoneTypes, pickPlaceConfig]);

  const loadRowsFromSession = useCallback(() => {
    const snap = loadPlacementSnapshot();
    return snap?.rows ?? [];
  }, []);

  useEffect(() => {
    const fromSession = loadRowsFromSession();
    if (fromSession.length) {
      setCsvRows(fromSession);
      return;
    }
    const fromScene = loadRowsFromScene();
    if (fromScene.length) setCsvRows(fromScene);
  }, [loadRowsFromScene, loadRowsFromSession]);

  useEffect(() => {
    setPlanningBundle(loadPlanningBundle());
    const pending = loadGlueStripSnapshot();
    const bundle = loadPlanningBundle();
    const pushGlue = (snap: NonNullable<ReturnType<typeof loadGlueStripSnapshot>>) =>
      syncGlueStripToRuntime(snap)
        .then(() =>
          appendLog(
            `Yapışkan levha: ${snap.cols}×${snap.rows} (${snap.cells.length} karo)`,
          ),
        )
        .catch((e) =>
          appendLog(`Yapışkan levha: ${e instanceof Error ? e.message : e}`),
        );

    if (bundle && pending) {
      void pushGlue(pending).finally(() => void refreshAux());
    } else if (pending) {
      void pushGlue(pending).finally(() => void refreshAux());
    } else {
      if (bundle) {
        appendLog(
          `Planlama: ${bundle.csvRowCount} CSV, yapışkan ${bundle.glueCols}×${bundle.glueRows}`,
        );
      }
      void refreshAux();
    }
    // P2-B12: recursive setTimeout ile dynamic backoff — setInterval yerine.
    // Offline iken 8s→16s→32s; online iken 8s sabit.
    let timer: ReturnType<typeof setTimeout>;
    const scheduleNext = () => {
      timer = setTimeout(() => {
        void refreshAux().finally(() => scheduleNext());
      }, refreshBackoffRef.current);
    };
    scheduleNext();
    return () => clearTimeout(timer);
  }, [refreshAux, appendLog]);

  const syncStatus = useCallback(() => {
    getJobStatus()
      .then((st) => {
        setPhase(st.phase);
        setIndex(st.index);
        setTotal(st.total);
        if (st.phase !== 'paused') setGuiding(false);
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    const config = getDefaultRuntimeClientConfig();
    let wasOpen = false; // her yeniden denemede günlüğe yazma
    controlRef.current = connectControlSocket(config, {
      onEvent: (ev: RuntimeEvent) => {
        appendLog(runtimeEventToLogText(ev));
        if (ev.evt === 'state') {
          setPhase(ev.data.phase);
          if (ev.data.phase !== 'paused') setGuiding(false);
          if (ev.data.phase === 'running' || ev.data.phase === 'preparing' || ev.data.phase === 'ready') setNotice(null);
          setIndex(ev.data.i);
          setTotal(ev.data.total);
        }
        if (ev.evt === 'placed') {
          setIndex(ev.data.i);
          const sec = ev.data.took_ms / 1000;
          setSecondsPerStone((prev) => (prev === null ? sec : prev * 0.9 + sec * 0.1));
        }
        if (ev.evt === 'error') {
          setNotice(errorNotice(ev.data.code, ev.data.msg));
          // Hata olayı yeni durumu taşımaz; ekranda geçersiz bir «Devam et» kalmasın.
          if (ev.data.code === 'estop') {
            setPhase('error');
            setGuiding(false);
          } else {
            syncStatus();
          }
        }
        if (ev.evt === 'stone_load_required' || ev.evt === 'operator_feed_required') {
          setNotice({ tone: 'ask', text: runtimeEventToLogText(ev) });
        }
        if (ev.evt === 'ai_status') {
          const s = ev.data.status;
          if (
            s === 'uninitialized' ||
            s === 'loading' ||
            s === 'warming_up' ||
            s === 'ready' ||
            s === 'error'
          ) {
            setAiStatus(s);
          }
        }
        if (ev.evt === 'glue_cell') {
          // Backend ``glue_cell`` event'i 1-indeksli cell numarası yollar
          // (``glue.cursor + 1``). Frontend tarafında ``GlueSheetStatus.cursor``
          // ise tüketilen hücre sayısı (0-indeksli, backend ile uyumlu).
          // Tutarlılık için ``cell - 1`` saklayıp ``Math.max`` ile monoton tutuyoruz.
          setGlueStatus((prev) => {
            if (!prev) return prev;
            const consumed = Math.max(prev.cursor, ev.data.cell - 1);
            return {
              ...prev,
              cursor: consumed,
              remaining: Math.max(0, prev.total - consumed),
            };
          });
        }
        if (ev.evt === 'fabric_guide') setGuiding(true);
        if (ev.evt === 'fabric_guide' || ev.evt === 'state') setFabricTick((n) => n + 1);
        if (ev.evt === 'glue_sheet_exhausted') {
          // Levha bitti → backend fazı 'paused' yapıyor; UI senkron kalsın.
          setPhase('paused');
          setNotice({ tone: 'ask', text: runtimeEventToLogText(ev), glue: true });
        }
        if (ev.evt === 'job_complete') setPhase('complete');
      },
      // Makine servisi ne zaman açılırsa açılsın bağlan; vazgeçme.
      reconnect: { maxAttempts: Infinity, maxDelayMs: 5000 },
      onOpen: () => {
        setControlOpen(true);
        wasOpen = true;
        setRuntimeOnline(true);
        appendLog('Makineye bağlanıldı');
        // Sayfa iş sürerken açıldıysa ya da bağlantı koptuysa durum makineden alınır.
        syncStatus();
      },
      onClose: () => {
        setControlOpen(false);
        setRuntimeOnline(false);
        if (wasOpen) appendLog('Makine bağlantısı kapandı');
        wasOpen = false;
      },
      onError: () => {
        // P1-16: onError handler yoktu; WS hatası sessizce yutuluyordu.
        setRuntimeOnline(false);
      },
    });
    return () => controlRef.current?.close();
  }, [appendLog, syncStatus]);

  const handleUploadJob = async () => {
    setLoading(true);
    try {
      let rows = loadRowsFromScene();
      let csv: string;

      if (rows.length) {
        const orders = buildPlacementOrders(dxfScene!, stoneTypes, pickPlaceConfig);
        // Satırlar taş türüne göre sıralı gelir. Hazneli makine (Klipper) tür değişince durup
        // yeni taşı ister; eski makine karışık işi runtime'da reddeder.
        csv = placementOrdersToCsv(orders);
        savePlacementSnapshot({
          rows,
          csv,
          fileName: selectedDxfFile?.name,
        });
      } else {
        const snap = loadPlacementSnapshot();
        if (!snap?.rows.length) {
          appendLog(
            'Yerleştirme listesi yok. Tasarım ekranında taşları seçip «Makineye gönder» deyin.',
          );
          return;
        }
        rows = snap.rows;
        csv = snap.csv;
      }

      setCsvRows(rows);
      const { jobId } = await uploadJob({
        csv,
        dxf: selectedDxfFile ?? undefined,
        fileName: selectedDxfFile?.name,
      });
      const st = await getJobStatus();
      setPhase(st.phase);
      setIndex(st.index);
      setTotal(st.total);
      appendLog(`İş yüklendi (${rows.length} taş): ${jobId}`);
      await refreshAux();
    } catch (e) {
      const text = e instanceof Error ? e.message : String(e);
      setNotice({ tone: 'error', text });
      appendLog(`Yükleme hatası: ${text}`);
    } finally {
      setLoading(false);
    }
  };

  const sendCmd = (cmd: ControlCommand) => controlRef.current?.send(cmd);

  // Falcon açılışta yüklenmez; "uninitialized" iken Kare Al tıklanabilir (yüklemeyi başlatır).
  // Seri mod ise hazır olana kadar kilitli kalır, yoksa yüklenirken istek yağdırır.
  const falconBusy = aiStatus != null && aiStatus !== 'ready';
  const snapshotBlocked = falconBusy && aiStatus !== 'uninitialized';

  const [settingsTab, setSettingsTab] = useState('glue');
  const openSettings = (tab: string) => {
    setSettingsTab(tab);
    setSettingsOpen(true);
  };
  const scanLabel = serialDetect
    ? 'Taranıyor…'
    : aiLoading
      ? 'Taranıyor…'
      : aiStatus === 'warming_up' || aiStatus === 'loading'
        ? 'Model yükleniyor…'
        : 'Taşları tara';

  return (
    <div className="flex h-dvh flex-col overflow-hidden bg-background text-foreground">
      <AppHeader>
        <span className="mr-2 hidden sm:inline">
          <StatusDot
            tone={online === null ? 'idle' : !online || phase === 'error' ? 'bad' : phase === 'paused' ? 'warn' : 'ok'}
          >
            {online === null ? 'Bağlanıyor…' : !online ? 'Bağlantı yok' : guiding ? 'Hizalama bekliyor' : PHASE_LABELS[phase]}
          </StatusDot>
        </span>
        <Button size="sm" variant="ghost" onClick={() => setSettingsOpen(true)}>
          <Settings2 />
          Ayarlar
        </Button>
      </AppHeader>

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <main className="flex h-[38vh] min-w-0 shrink-0 flex-col lg:h-auto lg:flex-1">
          <div className="relative min-h-0 flex-1 overflow-hidden bg-black">
            {aiSnapshotResult?.image_base64 ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={aiSnapshotResult.image_base64}
                alt="Bulunan taşların işaretlendiği son kare"
                className="absolute inset-0 h-full w-full object-contain"
              />
            ) : (
              <LiveCameraView enabled={runtimeOnline !== false} fill className="absolute inset-0 h-full w-full" />
            )}
            <p className="pointer-events-none absolute left-3 top-3 rounded-md bg-black/70 px-2.5 py-1.5 text-sm tabular-nums text-white">
              {aiSnapshotResult
                ? `${detectedObjects.length} taş bulundu${detectLatencyMs !== null ? `, ${(detectLatencyMs / 1000).toLocaleString('tr-TR', { maximumFractionDigits: 2 })} sn` : ''}${serialDetect && detectFps !== null ? `, saniyede ${detectFps.toFixed(1)} kare` : ''}`
                : runtimeOnline === false
                  ? 'Görüntü yok'
                  : cameraReady
                  ? 'Tepsi, canlı'
                  : 'Kamera seçilmedi'}
              {aiStatus === 'error' && ' · model yüklenemedi'}
            </p>
            {aiSnapshotResult && !serialDetect && (
              <Button
                size="sm"
                variant="secondary"
                className="absolute right-3 top-3"
                onClick={() => {
                  setAiSnapshotResult(null);
                  setDetectedObjects([]);
                }}
              >
                Canlı görüntüye dön
              </Button>
            )}
          </div>
          <div className="flex shrink-0 flex-wrap items-center gap-3 border-t border-border bg-card px-4 py-2.5">
            <div className="min-w-0 basis-full sm:flex-1 sm:basis-0">
              <CameraDeviceSelector
                key={online ? 'bagli' : 'kopuk'} // bağlantı gelince kameraları yeniden al
                disabled={loading || !online}
                onSelected={(cfg: CameraSourceConfig) => {
                  setCameraReady(true);
                  appendLog(`Kamera bağlandı: ${cfg.kind} / ${cfg.source_id}`);
                }}
              />
            </div>
            <label className="flex cursor-pointer select-none items-center gap-2 text-sm text-muted-foreground">
              <Switch
                checked={serialDetect}
                onCheckedChange={handleSerialToggle}
                disabled={loading || !runtimeOnline || falconBusy}
              />
              Sürekli tara
            </label>
            <Button
              size="sm"
              variant="secondary"
              disabled={aiLoading || serialDetect || !runtimeOnline || snapshotBlocked}
              onClick={handleRunAiSnapshot}
              title={aiStatus === 'uninitialized' ? 'Model ilk kullanımda yüklenir, 1-3 dakika sürebilir' : undefined}
            >
              <ScanSearch />
              {scanLabel}
            </Button>
          </div>
        </main>

        <aside className="flex min-h-0 w-full flex-1 flex-col border-t border-border bg-card lg:w-[400px] lg:flex-none lg:border-l lg:border-t-0">
          <div className="shrink-0 border-b border-border">
            <JobControlPanel
              phase={phase}
              online={online}
              loading={loading}
              index={index}
              total={total}
              secondsPerStone={secondsPerStone}
              rowCount={csvRows.length}
              guiding={guiding}
              notice={notice}
              onLoad={handleUploadJob}
              onStart={() => sendCmd({ cmd: 'start' })}
              onPause={() => sendCmd({ cmd: 'pause' })}
              onResume={() => sendCmd({ cmd: 'resume' })}
              onRetry={() => void refreshAux()}
              onOpenGlue={() => openSettings('glue')}
            />
          </div>
          <div className="min-h-0 flex-1 divide-y divide-border overflow-y-auto">
            {runtimeOnline && phase !== 'running' && phase !== 'stopping' && (
              <section className="space-y-3 p-4">
                {!guiding && <h2 className="text-sm font-semibold">Kumaş</h2>}
                <FabricPanel tick={fabricTick} active={guiding} onLog={appendLog} onGuide={setGuiding} />
              </section>
            )}
            <section className="p-4">
              <Tabs defaultValue="rows">
                <TabsList className="mb-3 grid w-full grid-cols-3">
                  <TabsTrigger value="rows">Taşlar</TabsTrigger>
                  <TabsTrigger value="summary">Özet</TabsTrigger>
                  <TabsTrigger value="log">Olaylar</TabsTrigger>
                </TabsList>
                <TabsContent value="rows">
                  <PlacementJobTable rows={csvRows} activeIndex={index} phase={phase} />
                </TabsContent>
                <TabsContent value="summary">
                  <PlanningSummaryCard
                    bundle={planningBundle}
                    glueStatus={glueStatus}
                    csvRowCount={csvRows.length}
                    fileName={selectedDxfFile?.name}
                  />
                </TabsContent>
                <TabsContent value="log" className="max-h-[360px] overflow-y-auto">
                  <EventLog entries={logEntries} />
                </TabsContent>
              </Tabs>
            </section>
          </div>
          <StopBar
            phase={phase}
            online={online}
            onStop={() => sendCmd({ cmd: 'stop' })}
            onEstop={() => sendCmd({ cmd: 'estop' })}
          />
        </aside>
      </div>

      <Sheet open={settingsOpen} onOpenChange={setSettingsOpen}>
        <SheetContent className="flex w-full flex-col gap-0 bg-card p-0 sm:max-w-lg">
          <SheetHeader className="p-6 pb-4">
            <SheetTitle>Ayarlar</SheetTitle>
            <SheetDescription>Makine kurulurken ya da parça değişince kullanılır.</SheetDescription>
          </SheetHeader>
          <Tabs value={settingsTab} onValueChange={setSettingsTab} className="flex min-h-0 flex-1 flex-col">
            <TabsList className="mx-6 grid grid-cols-4">
              <TabsTrigger value="glue">Yapıştırıcı</TabsTrigger>
              <TabsTrigger value="vision">Kamera</TabsTrigger>
              <TabsTrigger value="cal">Konum</TabsTrigger>
              <TabsTrigger value="motion">Makine</TabsTrigger>
            </TabsList>
            <div className="min-h-0 flex-1 overflow-y-auto p-6">
              <TabsContent value="glue" className="mt-0 space-y-6">
                <DispenserPanel onLog={appendLog} />
                <GlueSheetStatusPanel
                  status={glueStatus}
                  loading={glueLoading}
                  error={glueError}
                  runtimeOnline={runtimeOnline}
                  activeIndex={index}
                  phase={phase}
                  onReset={async () => {
                    try {
                      await resetGlueSheet();
                      await refreshAux();
                      appendLog('Yapıştırıcı sayacı sıfırlandı');
                    } catch (e) {
                      appendLog(`Sayaç sıfırlanamadı: ${e instanceof Error ? e.message : e}`);
                    }
                  }}
                />
              </TabsContent>
              <TabsContent value="vision" className="mt-0 space-y-6">
                <VisionTunePanel objects={detectedObjects} aiSnapshotResult={aiSnapshotResult} />
              </TabsContent>
              <TabsContent value="cal" className="mt-0">
                <CalibrationPanel summary={calSummary} onRefresh={refreshAux} />
              </TabsContent>
              <TabsContent value="motion" className="mt-0 space-y-6">
                <MotionPortSelector
                  disabled={loading}
                  onSelected={(status) =>
                    appendLog(status.mock_hardware ? 'Taklit makine seçildi' : `Makine bağlantısı: ${status.serial_port}`)
                  }
                />
                <MotionConfigPanel disabled={loading} onSaved={() => appendLog('Hareket ayarları kaydedildi')} />
              </TabsContent>
            </div>
          </Tabs>
        </SheetContent>
      </Sheet>
    </div>
  );
}
