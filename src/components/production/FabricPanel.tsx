'use client';

import { useCallback, useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { getDefaultRuntimeClientConfig } from '@/lib/runtimeClient';

type Pt = [number, number];

interface FabricStatus {
  bed: [number, number, number, number];
  contour: Pt[];
  refs: Pt[];
  targets: Pt[];
  guide: { step: number; total: number; ready: boolean } | null;
  pieces: number;
  button: boolean;
}

/**
 * Kumaş hizalama: lazer referansları sırayla gösterir. Makinedeki mavi butonun
 * kısa ve uzun basışı burada iki düğmedir. ``tick`` değişince durum yeniden okunur.
 */
export default function FabricPanel({
  tick,
  active,
  onLog,
  onGuide,
}: {
  tick: number;
  /** İş gerçekten hizalama bekliyor mu; acil durdurmadan sonra düğmeler kalmasın. */
  active: boolean;
  onLog: (msg: string) => void;
  /** Hizalama başlayınca ve bitince haber verir. */
  onGuide: (active: boolean) => void;
}) {
  const base = getDefaultRuntimeClientConfig().restBaseUrl;
  const [st, setSt] = useState<FabricStatus | null>(null);
  const [msg, setMsg] = useState<string | null>(null);

  const call = useCallback(
    async (path = '', body?: unknown): Promise<FabricStatus> => {
      const res = await fetch(`${base}/api/fabric${path}`, {
        method: body ? 'POST' : 'GET',
        headers: body ? { 'Content-Type': 'application/json' } : undefined,
        body: body ? JSON.stringify(body) : undefined,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const d = (data as { detail?: unknown }).detail;
        throw new Error(typeof d === 'string' ? d : `Kumaş isteği başarısız (${res.status})`);
      }
      return data as FabricStatus;
    },
    [base],
  );

  useEffect(() => {
    call()
      .then((s) => {
        setSt(s);
        onGuide(s.guide !== null);
      })
      .catch((e) => setMsg(e instanceof Error ? e.message : String(e)));
  }, [call, tick, onGuide]);

  const press = async (kind: 'next' | 'start') => {
    setMsg(null);
    try {
      await call('/press', { press: kind });
    } catch (e) {
      const text = e instanceof Error ? e.message : String(e);
      setMsg(text);
      onLog(text);
    }
  };

  if (!st) return msg ? <p className="text-sm text-muted-foreground">{msg}</p> : null;
  if (!st.contour.length) {
    return (
      <p className="text-sm text-muted-foreground">
        Bu işte lazerle hizalama yok. Tasarım ekranında kumaşın kenarını seçerseniz açılır.
      </p>
    );
  }

  const [x1, x2, y1, y2] = st.bed;
  const g = active ? st.guide : null;
  return (
    <div className="space-y-3 text-sm">

      {g ? (
        <div className="space-y-2" aria-live="polite">
          <p className="text-base font-medium">
            {g.step === 0 && !g.ready
              ? 'Kumaşın 1. köşesini artının ortasına koyun, kenarlarını artının kollarına hizalayın.'
              : g.step === 0
                ? '1. köşe hâlâ artının ortasında mı, bakın.'
                : `1. köşeyi kaydırmadan kumaşı çevirin, ${g.step + 1}. köşeyi artının ortasına getirin.`}
          </p>
          <div className="grid grid-cols-2 gap-2">
            <Button variant={g.ready ? 'secondary' : 'default'} className="h-12" onClick={() => press('next')}>
              {g.step + 1 < g.total ? 'Sıradaki nokta' : '1. noktaya dön'}
            </Button>
            <Button variant={g.ready ? 'default' : 'secondary'} className="h-12" disabled={!g.ready} onClick={() => press('start')}>
              Dizmeye başla
            </Button>
          </div>
          {st.button && (
            <p className="text-sm text-muted-foreground">
              Makinedeki mavi buton: kısa bas = sıradaki nokta, basılı tut = başla. Başlamadan elinizi kafadan çekin.
            </p>
          )}
        </div>
      ) : (
        <p className="text-sm text-muted-foreground">
          Başlatınca lazer 1. köşede bekler. Kumaş bitince sıradaki için yine 1. köşeye gelir.
        </p>
      )}

      <svg
        viewBox={`-18 -18 ${x2 - x1 + 36} ${y2 - y1 + 36}`}
        className="max-h-[220px] w-full rounded-lg bg-background"
        role="img"
        aria-label="Kumaşın levhadaki yeri ve referans noktaları"
      >
        <polygon
          points={st.contour.map(([x, y]) => `${x - x1},${y2 - y}`).join(' ')}
          fill="hsl(var(--primary) / 0.12)"
          stroke="hsl(var(--primary))"
          strokeWidth={3}
        />
        {st.targets.map(([x, y], i) => (
          <circle key={i} cx={x - x1} cy={y2 - y} r={3} fill="#e8417a" />
        ))}
        {st.refs.map(([x, y], i) => (
          <g key={i}>
            <circle cx={x - x1} cy={y2 - y} r={g?.step === i ? 17 : 12} fill={g?.step === i ? '#e11d2e' : '#64748b'} />
            <text x={x - x1} y={y2 - y + 6} textAnchor="middle" fontSize={17} fill="#fff">
              {i + 1}
            </text>
          </g>
        ))}
      </svg>
      {st.pieces > 0 && <p className="text-xs">Biten kumaş: {st.pieces}</p>}
      {msg && <p className="text-xs text-destructive">{msg}</p>}
      <p className="text-sm text-muted-foreground">Haritada alt kenar tepsi tarafıdır. Lazere ve parlak yüzeylerdeki yansımasına bakmayın.</p>
    </div>
  );
}
