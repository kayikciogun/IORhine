'use client';

import { useMemo, useState } from 'react';
import { useRouter } from 'next/navigation';
import { Download, Loader2, Send } from 'lucide-react';
import { usePickPlace } from '@/contexts/PickPlaceContext';
import { useDxf } from '@/contexts/DxfContext';
import { buildPlacementOrders } from '@/operations/placementOrders';
import { downloadPlacementCsv, placementOrdersToCsv } from '@/operations/csvExport';
import { syncPlacementSnapshotFromScene } from '@/lib/placementSession';
import { sendPlanningToMachine } from '@/lib/planningPipeline';
import { countStones } from '@/lib/stoneShape';
import { Button } from '@/components/ui/button';

/** Son adım: işi makineye gönder ve üretim ekranına geç. */
export function SendPanel() {
  const router = useRouter();
  const { stoneTypes, pickPlaceConfig, fabricContourIds, fabricRefs } = usePickPlace();
  const { dxfScene, selectedDxfFile } = useDxf();
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const count = useMemo(() => countStones(dxfScene, stoneTypes), [dxfScene, stoneTypes]);
  const missing = !dxfScene ? 'Önce bir çizim açın' : count === 0 ? 'Önce taşları seçin' : null;

  const send = async () => {
    if (!dxfScene) return;
    setSending(true);
    setError(null);
    const result = await sendPlanningToMachine({
      scene: dxfScene,
      stoneTypes,
      config: pickPlaceConfig,
      fileName: selectedDxfFile?.name,
      requireGluePreview: false,
      gluePreviewDone: false,
      fabricContourIds,
      fabricRefs,
    });
    setSending(false);
    if (result.ok) router.push('/production');
    else setError(result.message);
  };

  return (
    <div className="space-y-2 border-t border-border p-4">
      {error && (
        <p role="alert" className="text-sm text-red-400">
          {error}
        </p>
      )}
      <Button className="h-12 w-full text-base" onClick={() => void send()} disabled={!!missing || sending}>
        {sending ? <Loader2 className="animate-spin" /> : <Send />}
        {sending ? 'Gönderiliyor…' : 'Makineye gönder'}
      </Button>
      <p className="text-center text-sm text-muted-foreground">
        {missing ??
          `${count} taş, ${stoneTypes.length} tür${fabricContourIds.length ? ', lazerle hizalama açık' : ', hizalama yok'}`}
      </p>
    </div>
  );
}

/** Yerleştirme listesini dosya olarak gör ya da indir. */
export function CsvTools() {
  const { stoneTypes, pickPlaceConfig } = usePickPlace();
  const { dxfScene, selectedDxfFile } = useDxf();
  const [show, setShow] = useState(false);
  const csv = useMemo(
    () => (show && dxfScene ? placementOrdersToCsv(buildPlacementOrders(dxfScene, stoneTypes, pickPlaceConfig)) : ''),
    [show, dxfScene, stoneTypes, pickPlaceConfig],
  );
  const empty = !dxfScene || !stoneTypes.some((s) => s.contourIds.length);

  const download = () => {
    if (!dxfScene) return;
    syncPlacementSnapshotFromScene(dxfScene, stoneTypes, pickPlaceConfig, selectedDxfFile?.name);
    downloadPlacementCsv(placementOrdersToCsv(buildPlacementOrders(dxfScene, stoneTypes, pickPlaceConfig)));
  };

  return (
    <div className="space-y-2">
      <h3 className="text-sm font-medium">Yerleştirme listesi (CSV)</h3>
      <div className="flex gap-2">
        <Button size="sm" variant="secondary" disabled={empty} onClick={() => setShow((s) => !s)}>
          {show ? 'Listeyi gizle' : 'Listeyi göster'}
        </Button>
        <Button size="sm" variant="secondary" disabled={empty} onClick={download}>
          <Download />
          İndir
        </Button>
      </div>
      {show && !empty && (
        <pre className="max-h-60 overflow-auto rounded-md bg-background p-3 font-mono text-xs">{csv}</pre>
      )}
    </div>
  );
}
