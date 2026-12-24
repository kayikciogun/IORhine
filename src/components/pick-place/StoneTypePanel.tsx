'use client';

import { useMemo, useState } from 'react';
import { Pencil, Trash2 } from 'lucide-react';
import { usePickPlace } from '@/contexts/PickPlaceContext';
import { useDxf } from '@/contexts/DxfContext';
import { countStones } from '@/lib/stoneShape';
import { parseMm } from '@/lib/stoneColors';
import { Button } from '@/components/ui/button';
import { cn } from '@/lib/utils';
import StoneFields, { type StoneDraft } from './StoneFields';

/** Taş türleri. Satıra tıklayınca o türün taşları çizimde öne çıkar. */
export default function StoneTypePanel() {
  const { stoneTypes, activeStoneTypeId, setActiveStoneTypeId, removeStoneType, updateStoneType } = usePickPlace();
  const { dxfScene } = useDxf();
  const counts = useMemo(
    () => new Map(stoneTypes.map((s) => [s.id, countStones(dxfScene, [s])])),
    [dxfScene, stoneTypes],
  );
  const [editId, setEditId] = useState<string | null>(null);
  const [draft, setDraft] = useState<StoneDraft>({ name: '', color: '', thickness: '' });

  if (!stoneTypes.length) {
    return (
      <p className="text-sm text-muted-foreground">
        Çizimde taşların yerini gösteren çizgileri seçin, alttaki çubuktan «Yeni taş yap» deyin.
      </p>
    );
  }

  return (
    <ul className="-mx-2 space-y-0.5">
      {stoneTypes.map((s) => {
        if (editId === s.id) {
          const mm = parseMm(draft.thickness);
          return (
            <li key={s.id} className="rounded-lg bg-secondary/60 p-3">
              <form
                className="space-y-3"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!draft.name.trim() || mm === null) return;
                  updateStoneType(s.id, { name: draft.name.trim(), color: draft.color, thickness: mm });
                  setEditId(null);
                }}
              >
                <StoneFields id={s.id} value={draft} onChange={setDraft} />
                <div className="flex justify-end gap-2">
                  <Button type="button" size="sm" variant="ghost" onClick={() => setEditId(null)}>
                    Vazgeç
                  </Button>
                  <Button type="submit" size="sm" disabled={!draft.name.trim() || mm === null}>
                    Kaydet
                  </Button>
                </div>
              </form>
            </li>
          );
        }
        const active = activeStoneTypeId === s.id;
        return (
          <li key={s.id} className={cn('flex items-center rounded-lg', active ? 'bg-secondary' : 'hover:bg-secondary/50')}>
            <button
              type="button"
              aria-pressed={active}
              title={active ? 'Hepsini göster' : 'Çizimde öne çıkar'}
              onClick={() => setActiveStoneTypeId(active ? null : s.id)}
              className="flex min-w-0 flex-1 items-center gap-3 rounded-lg px-2 py-2 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <span className="h-4 w-4 shrink-0 rounded" style={{ backgroundColor: s.color }} aria-hidden />
              <span className="min-w-0 flex-1 truncate text-sm">{s.name}</span>
              <span className="shrink-0 text-sm tabular-nums text-muted-foreground">
                {counts.get(s.id) ?? 0} adet, {(s.thickness ?? 2).toLocaleString('tr-TR')} mm
              </span>
            </button>
            <Button
              size="icon"
              variant="ghost"
              className="h-8 w-8 text-muted-foreground"
              aria-label={`${s.name} düzenle`}
              title="Düzenle"
              onClick={() => {
                setDraft({ name: s.name, color: s.color, thickness: String(s.thickness ?? 2).replace('.', ',') });
                setEditId(s.id);
              }}
            >
              <Pencil />
            </Button>
            <Button
              size="icon"
              variant="ghost"
              className="h-8 w-8 text-muted-foreground hover:text-red-400"
              aria-label={`${s.name} sil`}
              title="Sil"
              onClick={() => removeStoneType(s.id)}
            >
              <Trash2 />
            </Button>
          </li>
        );
      })}
    </ul>
  );
}
