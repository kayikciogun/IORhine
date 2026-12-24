'use client';

import { useMemo, useState } from 'react';
import { ChevronDown, Crosshair, Eraser, Gem, Ruler, Shirt, X } from 'lucide-react';
import { usePickPlace } from '@/contexts/PickPlaceContext';
import { useDxf } from '@/contexts/DxfContext';
import { useSelection } from '@/components/dxf-viewer/useSelection';
import { contourIdOf, followFabricContour, pickedPoints } from '@/lib/fabricContour';
import { collectStones, wholeContours } from '@/lib/stoneShape';
import { nextStoneColor, parseMm } from '@/lib/stoneColors';
import { Button } from '@/components/ui/button';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import StoneFields, { type StoneDraft } from './StoneFields';

type SceneObject = Parameters<typeof contourIdOf>[0];

/** Çizimde bir şey seçilince altta çıkan işlem çubuğu; seçim yoksa kısa ipucu gösterir. */
export default function SelectionBar({
  measure,
  onMeasure,
}: {
  measure: boolean;
  onMeasure: (on: boolean) => void;
}) {
  const {
    stoneTypes,
    addStoneType,
    assignContoursToType,
    unassignContours,
    fabricContourIds,
    setFabricContourIds,
    fabricRefs,
    setFabricRefs,
  } = usePickPlace();
  const { dxfScene } = useDxf();
  const { selectedObjectsSet, clearSelection } = useSelection();
  const [error, setError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [draft, setDraft] = useState<StoneDraft>({ name: '', color: '', thickness: '2' });

  const points = useMemo(() => pickedPoints(selectedObjectsSet), [selectedObjectsSet]);
  // Kutu seçimi köşe noktalarını da yakalar; taş ve kumaş yalnız çizgilerden olur.
  const lines = useMemo(
    () =>
      [...selectedObjectsSet]
        .filter((o) => (o as SceneObject).userData?.type !== 'POINT')
        .map((o) => contourIdOf(o as SceneObject)),
    [selectedObjectsSet],
  );
  // Çoklu çizginin tek parçasına tıklamak bütün taşı seçer.
  const stoneLines = useMemo(() => (dxfScene ? wholeContours(dxfScene, lines) : lines), [dxfScene, lines]);
  const stones = useMemo(() => (dxfScene ? collectStones(dxfScene, stoneLines).length : 0), [dxfScene, stoneLines]);
  const newRefs = useMemo(
    () => [...fabricRefs, ...points.filter((p) => !fabricRefs.some((r) => Math.hypot(r.x - p.x, r.y - p.y) < 0.1))],
    [fabricRefs, points],
  );
  const assigned = lines.some((id) => stoneTypes.some((s) => s.contourIds.includes(id)));

  const done = () => {
    setError(null);
    setAdding(false);
    clearSelection();
  };

  if (!selectedObjectsSet.size) {
    return (
      <p className="pointer-events-none absolute inset-x-0 bottom-4 z-10 px-4 text-center text-sm text-muted-foreground">
        Tıkla: seç · Ctrl ile tıkla: ekle · Sürükle: kutuyla seç
      </p>
    );
  }

  const openStone = (open: boolean) => {
    if (open) {
      setDraft({
        name: `Taş ${stoneTypes.length + 1}`,
        color: nextStoneColor(stoneTypes.map((s) => s.color)),
        thickness: draft.thickness,
      });
      setError(null);
    }
    setAdding(open);
  };

  const addStone = () => {
    const mm = parseMm(draft.thickness);
    if (!draft.name.trim() || mm === null) {
      setError('Taş adını ve 0 ile 20 mm arasında bir kalınlık yazın');
      return;
    }
    const id = `stone_${Date.now()}`;
    addStoneType({ id, name: draft.name.trim(), color: draft.color, contourIds: [], thickness: mm });
    assignContoursToType(id, stoneLines);
    done();
  };

  const makeFabric = () => {
    if (!dxfScene) return;
    try {
      setFabricContourIds(followFabricContour(dxfScene, lines).ids);
      done();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="absolute inset-x-0 bottom-4 z-20 flex flex-col items-center gap-2 px-4">
      {error && !adding && (
        <p role="alert" className="rounded-md bg-destructive px-3 py-2 text-sm text-destructive-foreground">
          {error}
        </p>
      )}
      <div
        role="toolbar"
        aria-label="Seçim işlemleri"
        className="flex max-w-full flex-wrap items-center justify-center gap-1.5 rounded-xl border border-border bg-popover p-1.5 shadow-xl"
      >
        {points.length > 0 ? (
          <>
            <span className="px-2 text-sm">{points.length === 1 ? 'Köşe seçildi' : `${points.length} köşe seçildi`}</span>
            <Button
              size="sm"
              disabled={!fabricContourIds.length || newRefs.length > 3 || newRefs.length === fabricRefs.length}
              onClick={() => {
                setFabricRefs(newRefs);
                done();
              }}
            >
              <Crosshair />
              {newRefs.length > 3
                ? 'En çok 3 köşe olur'
                : newRefs.length === fabricRefs.length
                  ? 'Zaten lazer köşesi'
                  : !fabricContourIds.length
                    ? 'Önce kumaş çizgisini seçin'
                    : `${newRefs.length}. lazer köşesi yap`}
            </Button>
          </>
        ) : (
          <>
            <span className="px-2 text-sm tabular-nums">{lines.length} çizgi</span>
            <Popover open={adding} onOpenChange={openStone}>
              <PopoverTrigger asChild>
                <Button size="sm" disabled={!lines.length}>
                  <Gem />
                  Yeni taş yap
                </Button>
              </PopoverTrigger>
              <PopoverContent side="top" align="center" className="w-80">
                <form
                  className="space-y-3"
                  onSubmit={(e) => {
                    e.preventDefault();
                    addStone();
                  }}
                >
                  <StoneFields id="new-stone" value={draft} onChange={setDraft} />
                  {error && <p className="text-xs text-red-400">{error}</p>}
                  <Button type="submit" size="sm" className="w-full">
                    {stones} taşı ekle
                  </Button>
                </form>
              </PopoverContent>
            </Popover>
            {stoneTypes.length > 0 && (
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <Button size="sm" variant="secondary" disabled={!lines.length}>
                    Var olan taşa ekle
                    <ChevronDown />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent side="top">
                  {stoneTypes.map((s) => (
                    <DropdownMenuItem
                      key={s.id}
                      onSelect={() => {
                        assignContoursToType(s.id, stoneLines);
                        done();
                      }}
                    >
                      <span className="mr-2 h-3 w-3 rounded-sm" style={{ backgroundColor: s.color }} aria-hidden />
                      {s.name}
                    </DropdownMenuItem>
                  ))}
                </DropdownMenuContent>
              </DropdownMenu>
            )}
            <Button size="sm" variant="secondary" disabled={!lines.length} onClick={makeFabric}>
              <Shirt />
              Kumaş kenarı yap
            </Button>
            {assigned && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  unassignContours(stoneLines);
                  done();
                }}
              >
                <Eraser />
                Taş olmaktan çıkar
              </Button>
            )}
          </>
        )}
        <Button
          size="sm"
          variant={measure ? 'secondary' : 'ghost'}
          aria-pressed={measure}
          onClick={() => onMeasure(!measure)}
        >
          <Ruler />
          Ölçü
        </Button>
        <Button size="icon" variant="ghost" className="h-9 w-9" aria-label="Seçimi bırak" title="Seçimi bırak" onClick={done}>
          <X />
        </Button>
      </div>
    </div>
  );
}
