'use client';

import { useEffect, useMemo, useState } from 'react';
import dynamic from 'next/dynamic';
import { useDxf } from '@/contexts/DxfContext';
import { usePickPlace } from '@/contexts/PickPlaceContext';
import { debug } from '@/Utils/debug';
import { clearAppSession } from '@/lib/appSessionStore';
import { countStones } from '@/lib/stoneShape';
import { cn } from '@/lib/utils';
import { Check, ChevronDown, FilePlus2, FileUp } from 'lucide-react';
import initCavc, { on_load as cavcOnLoad } from '../../public/wasm/v0aigcode_cavalier_ffi.js';
import AppHeader from '@/components/layout/AppHeader';
import StoneTypePanel from '@/components/pick-place/StoneTypePanel';
import FabricCard from '@/components/pick-place/FabricCard';
import SelectionBar from '@/components/pick-place/SelectionBar';
import StripPreview from '@/components/pick-place/StripPreview';
import { CsvTools, SendPanel } from '@/components/pick-place/ExportPanel';
import { Button } from '@/components/ui/button';
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from '@/components/ui/collapsible';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from '@/components/ui/alert-dialog';

// DxfViewer Three.js kullanır, client-side render edilmeli
const DxfViewer = dynamic(() => import('@/components/dxf-viewer/DxfViewer'), { ssr: false });

export default function PickPlaceHome() {
  const { selectedDxfFile, setSelectedDxfFile, dxfSessionHydrated, clearDxfSession, dxfScene } = useDxf();
  const { activeStoneTypeId, stoneTypes, fabricContourIds, fabricRefs } = usePickPlace();
  const [measure, setMeasure] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);

  // WASM Init
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        await initCavc('/wasm/v0aigcode_cavalier_ffi_bg.wasm');
        if (!cancelled) {
          try { cavcOnLoad(); } catch { }
          debug.log('[WASM] Cavalier Contours WASM başarıyla başlatıldı');
          (window as any).__CAVALIER_WASM_READY__ = true;
        }
      } catch (e) {
        if (!cancelled) console.error('[WASM] Cavalier Contours init hatası:', e);
      }
    })();
    return () => { cancelled = true };
  }, []);

  const openFile = (file?: File) => {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith('.dxf')) {
      setFileError('Bu dosya DXF değil. Çizimi DXF olarak kaydedip yeniden deneyin.');
      return;
    }
    setFileError(null);
    setSelectedDxfFile(file);
  };

  const handleDxfFileSelect = (event: React.ChangeEvent<HTMLInputElement>) => {
    openFile(event.target.files?.[0]);
    event.target.value = '';
  };

  const stoneCount = useMemo(() => countStones(dxfScene, stoneTypes), [dxfScene, stoneTypes]);

  return (
    <div className="flex h-dvh flex-col overflow-hidden bg-background text-foreground">
      <AppHeader>
        {selectedDxfFile && (
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <Button size="sm" variant="ghost">
                <FilePlus2 />
                Yeni proje
              </Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Yeni projeye başlansın mı?</AlertDialogTitle>
                <AlertDialogDescription>
                  Açık çizim, taş türleri ve kumaş seçimi silinir. Bu geri alınamaz.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel>Vazgeç</AlertDialogCancel>
                <AlertDialogAction
                  onClick={() => {
                    clearAppSession();
                    window.location.reload();
                  }}
                >
                  Sil ve başla
                </AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        )}
      </AppHeader>

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <main className="relative h-[48vh] min-w-0 shrink-0 overflow-hidden lg:h-auto lg:flex-1">
          {!dxfSessionHydrated ? (
            <p className="flex h-full items-center justify-center text-sm text-muted-foreground">Oturum yükleniyor…</p>
          ) : selectedDxfFile ? (
            <>
              <DxfViewer
                key={`${selectedDxfFile.name}-${selectedDxfFile.lastModified}`}
                initialFile={selectedDxfFile}
                isPickPlaceMode={true}
                showMeasure={measure}
                activeStoneTypeId={activeStoneTypeId}
              />
              <SelectionBar measure={measure} onMeasure={setMeasure} />
            </>
          ) : (
            <label
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                openFile(e.dataTransfer.files?.[0]);
              }}
              className="absolute inset-6 flex cursor-pointer flex-col items-center justify-center gap-3 rounded-xl border border-dashed border-input text-center transition-colors focus-within:ring-2 focus-within:ring-ring hover:border-primary hover:bg-card"
            >
              <FileUp className="h-10 w-10 text-muted-foreground" aria-hidden />
              <span className="text-lg font-medium">DXF çizimini buraya bırakın</span>
              <span className="text-sm text-muted-foreground">ya da tıklayıp dosya seçin</span>
              {fileError && <span role="alert" className="text-sm text-red-400">{fileError}</span>}
              <input type="file" accept=".dxf" className="sr-only" onChange={handleDxfFileSelect} />
            </label>
          )}
        </main>

        <aside className="flex min-h-0 w-full flex-1 flex-col border-t border-border bg-card lg:w-[380px] lg:flex-none lg:border-l lg:border-t-0">
          <div className="min-h-0 flex-1 divide-y divide-border overflow-y-auto">
            <Step n={1} title="Çizim" done={!!selectedDxfFile}>
              {selectedDxfFile ? (
                <div className="flex items-center gap-2">
                  <span className="min-w-0 flex-1 truncate text-sm" title={selectedDxfFile.name}>
                    {selectedDxfFile.name}
                  </span>
                  <Button size="sm" variant="ghost" className="text-muted-foreground" onClick={() => clearDxfSession()}>
                    Kapat
                  </Button>
                </div>
              ) : (
                <p className="text-sm text-muted-foreground">Taşların ve kumaşın çizildiği DXF dosyasını açın.</p>
              )}
            </Step>
            <Step n={2} title="Kumaş" note="isteğe bağlı" done={fabricContourIds.length > 0 && fabricRefs.length !== 1}>
              <FabricCard />
            </Step>
            <Step n={3} title="Taşlar" note={stoneCount ? `${stoneCount} adet` : undefined} done={stoneCount > 0}>
              <StoneTypePanel />
            </Step>
            <Collapsible className="p-4">
              <CollapsibleTrigger className="flex w-full items-center justify-between rounded-md text-sm text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring [&[data-state=open]>svg]:rotate-180">
                Dosyalar ve şablon
                <ChevronDown className="h-4 w-4 transition-transform" aria-hidden />
              </CollapsibleTrigger>
              <CollapsibleContent className="space-y-6 pt-4">
                <CsvTools />
                <StripPreview />
              </CollapsibleContent>
            </Collapsible>
          </div>
          <SendPanel />
        </aside>
      </div>
    </div>
  );
}

function Step({
  n,
  title,
  note,
  done,
  children,
}: {
  n: number;
  title: string;
  note?: string;
  done: boolean;
  children: React.ReactNode;
}) {
  return (
    <section className="p-4">
      <h2 className="mb-2 flex items-center gap-2.5 text-sm font-semibold">
        <span
          className={cn(
            'flex h-6 w-6 items-center justify-center rounded-full text-xs',
            done ? 'bg-emerald-400 text-black' : 'border border-input text-muted-foreground',
          )}
        >
          {done ? <Check className="h-3.5 w-3.5" strokeWidth={3} aria-label="Tamam" /> : n}
        </span>
        {title}
        {note && <span className="font-normal text-muted-foreground">{note}</span>}
      </h2>
      <div className="pl-[34px]">{children}</div>
    </section>
  );
}
