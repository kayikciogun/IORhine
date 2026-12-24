'use client';

import { useCallback, useEffect, useRef, useState, type PointerEvent } from 'react';
import { Camera, Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { saveStonePhoto, takeStonePhoto, type StoneBox, type StoneInfo, type StonePhoto } from '@/lib/runtimeClient';

type Mark = 'true' | 'false' | null;
type Item = StoneBox & { mark: Mark };

const COLOR = { true: '#22c55e', false: '#ef4444', none: '#facc15' };

interface Props {
  stone: StoneInfo;
  onSaved: (s: StoneInfo) => void;
}

/** Fotoğraf çek, kutulara düz/ters de, bulunmayan taşa kutu çiz. */
export default function PhotoLabeler({ stone, onSaved }: Props) {
  const [photo, setPhoto] = useState<StonePhoto | null>(null);
  const [items, setItems] = useState<Item[]>([]);
  const [selected, setSelected] = useState(-1);
  const [draft, setDraft] = useState<StoneBox | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const svg = useRef<SVGSVGElement>(null);

  const run = async (job: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await job();
    } catch (e) {
      setError(e instanceof TypeError ? 'Makine programına ulaşılamıyor.' : e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const shoot = () =>
    run(async () => {
      const p = await takeStonePhoto();
      setPhoto(p);
      setItems(p.boxes.map((b) => ({ ...b, mark: null })));
      setSelected(p.boxes.length ? 0 : -1);
    });

  const save = () =>
    run(async () => {
      if (!photo) return;
      const bare = ({ mark: _mark, ...b }: Item) => b;
      const info = await saveStonePhoto(stone.id, {
        photo_id: photo.photo_id,
        labels: items.flatMap((i) => (i.mark ? [{ ...bare(i), label: i.mark }] : [])),
        ignore: items.filter((i) => !i.mark).map(bare),
      });
      setPhoto(null);
      setItems([]);
      setSelected(-1);
      onSaved(info);
    });

  const mark = useCallback(
    (m: Mark) => {
      if (selected < 0) return;
      const next = items.map((it, i) => (i === selected ? { ...it, mark: m } : it));
      setItems(next);
      if (!m) return;
      // Sıradaki işaretsiz taşa geç
      for (let k = 1; k < next.length; k++) {
        const i = (selected + k) % next.length;
        if (!next[i].mark) return setSelected(i);
      }
    },
    [items, selected],
  );

  const remove = useCallback(() => {
    if (selected < 0) return;
    setItems(items.filter((_, i) => i !== selected));
    setSelected(-1);
  }, [items, selected]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || (e.target as HTMLElement)?.tagName === 'INPUT') return;
      if (e.key === '1') mark('true');
      else if (e.key === '2') mark('false');
      else if (e.key === 'Delete' || e.key === 'Backspace') remove();
      else return;
      e.preventDefault();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [mark, remove]);

  const at = (e: PointerEvent) => {
    const m = svg.current?.getScreenCTM();
    if (!m || !photo) return { x: 0, y: 0 };
    const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(m.inverse());
    return {
      x: Math.round(Math.min(photo.width, Math.max(0, p.x))),
      y: Math.round(Math.min(photo.height, Math.max(0, p.y))),
    };
  };
  const tidy = (b: StoneBox): StoneBox => ({
    bx1: Math.min(b.bx1, b.bx2),
    by1: Math.min(b.by1, b.by2),
    bx2: Math.max(b.bx1, b.bx2),
    by2: Math.max(b.by1, b.by2),
  });

  const down = (e: PointerEvent<SVGSVGElement>) => {
    if (e.button !== 0) return;
    const { x, y } = at(e);
    e.currentTarget.setPointerCapture(e.pointerId);
    setDraft({ bx1: x, by1: y, bx2: x, by2: y });
  };
  const move = (e: PointerEvent) => {
    if (!draft) return;
    const { x, y } = at(e);
    setDraft({ ...draft, bx2: x, by2: y });
  };
  const up = () => {
    if (!draft || !photo) return;
    const b = tidy(draft);
    setDraft(null);
    const min = photo.width / 150;
    if (b.bx2 - b.bx1 > min && b.by2 - b.by1 > min) {
      setItems([...items, { ...b, mark: null }]);
      setSelected(items.length);
      return;
    }
    // Kısa dokunuş: altındaki en küçük kutuyu seç
    const hit = items
      .map((it, i) => ({ it, i }))
      .filter(({ it }) => b.bx1 >= it.bx1 && b.bx1 <= it.bx2 && b.by1 >= it.by1 && b.by1 <= it.by2)
      .sort((p, q) => (p.it.bx2 - p.it.bx1) * (p.it.by2 - p.it.by1) - (q.it.bx2 - q.it.bx1) * (q.it.by2 - q.it.by1))[0];
    setSelected(hit ? hit.i : -1);
  };

  const marked = items.filter((i) => i.mark).length;
  const line = photo ? photo.width / 500 : 1;

  return (
    <section className="flex min-h-0 min-w-0 flex-1 flex-col">
      <div className="flex min-h-0 flex-1 items-center justify-center bg-black p-2">
        {photo ? (
          <svg
            ref={svg}
            viewBox={`0 0 ${photo.width} ${photo.height}`}
            className="h-full w-full touch-none cursor-crosshair select-none"
            role="img"
            aria-label={`Tepsi fotoğrafı, ${items.length} kutu`}
            onPointerDown={down}
            onPointerMove={move}
            onPointerUp={up}
            onPointerCancel={() => setDraft(null)}
          >
            <image href={photo.image} width={photo.width} height={photo.height} />
            {items.map((b, i) => (
              <rect
                key={i}
                x={b.bx1}
                y={b.by1}
                width={b.bx2 - b.bx1}
                height={b.by2 - b.by1}
                fill={COLOR[b.mark ?? 'none']}
                fillOpacity={b.mark ? 0.22 : 0.05}
                stroke={i === selected ? '#ffffff' : COLOR[b.mark ?? 'none']}
                strokeWidth={i === selected ? line * 2 : line}
              />
            ))}
            {draft && (
              <rect
                x={tidy(draft).bx1}
                y={tidy(draft).by1}
                width={Math.abs(draft.bx2 - draft.bx1)}
                height={Math.abs(draft.by2 - draft.by1)}
                fill="none"
                stroke="#ffffff"
                strokeWidth={line}
                strokeDasharray={line * 4}
              />
            )}
          </svg>
        ) : (
          <div className="space-y-4 text-center">
            <p className="text-sm text-muted-foreground">Taşları tepside karıştırın, sonra fotoğraf çekin.</p>
            <Button size="lg" onClick={shoot} disabled={busy}>
              <Camera className="mr-2 h-4 w-4" />
              {busy ? 'Çekiliyor' : 'Fotoğraf çek'}
            </Button>
          </div>
        )}
      </div>

      {error && <p role="alert" className="border-t border-border px-4 py-2 text-sm text-red-400">{error}</p>}

      {photo && (
        <div className="flex flex-wrap items-center gap-2 border-t border-border bg-card px-4 py-3">
          <Button
            className="bg-emerald-700 text-white hover:bg-emerald-600"
            disabled={selected < 0}
            onClick={() => mark('true')}
          >
            Düz <kbd className="ml-2 opacity-70">1</kbd>
          </Button>
          <Button
            className="bg-red-700 text-white hover:bg-red-600"
            disabled={selected < 0}
            onClick={() => mark('false')}
          >
            Ters <kbd className="ml-2 opacity-70">2</kbd>
          </Button>
          <Button variant="ghost" size="icon" aria-label="Seçili kutuyu sil" disabled={selected < 0} onClick={remove}>
            <Trash2 className="h-4 w-4" />
          </Button>
          <p className="min-w-0 flex-1 text-sm text-muted-foreground">
            Kutusu olmayan taşın üstüne sürükleyip kutu çizin. {marked} / {items.length} işaretli.
          </p>
          <Button variant="outline" onClick={shoot} disabled={busy}>
            Yeniden çek
          </Button>
          <Button onClick={save} disabled={busy || marked === 0}>
            Kaydet
          </Button>
        </div>
      )}
    </section>
  );
}
