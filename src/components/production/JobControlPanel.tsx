'use client';

import Link from 'next/link';
import { Loader2, OctagonAlert, Pause, Play, RefreshCw, Square, Upload } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Progress } from '@/components/ui/progress';
import type { JobPhase } from '@/types/runtime';

/** Operatörün yapması gereken ya da bilmesi gereken son olay. */
export interface Notice {
  tone: 'ask' | 'error';
  text: string;
  /** Yapıştırıcı sayacı sıfırlanmadan devam edilemez. */
  glue?: boolean;
}

interface Props {
  phase: JobPhase;
  online: boolean | null;
  loading: boolean;
  index: number;
  total: number;
  secondsPerStone: number | null;
  rowCount: number;
  guiding: boolean;
  notice: Notice | null;
  onLoad: () => void;
  onStart: () => void;
  onPause: () => void;
  onResume: () => void;
  onRetry: () => void;
  onOpenGlue: () => void;
}

function timeLeft(stones: number, seconds: number): string {
  const min = Math.round((stones * seconds) / 60);
  if (min < 1) return 'bir dakikadan az kaldı';
  return min < 60 ? `yaklaşık ${min} dk kaldı` : `yaklaşık ${Math.floor(min / 60)} sa ${min % 60} dk kaldı`;
}

/** İşin o anki durumu ve tek ana düğme: sıradaki doğru adım. */
export default function JobControlPanel(p: Props) {
  const big = 'h-14 w-full text-base [&_svg]:size-5';
  const pct = p.total > 0 ? Math.round((p.index / p.total) * 100) : 0;
  const inJob = p.phase === 'running' || p.phase === 'paused' || p.phase === 'stopping';

  let title: string;
  let text: string | null = null;
  let action = null;

  if (p.online === false) {
    title = 'Makineye bağlanılamıyor';
    text = 'Ekrandaki acil durdur çalışmaz: gerekirse makinedeki kırmızı butona basın. Makine servisinin açık olduğunu kontrol edin.';
    action = (
      <Button className={big} variant="secondary" onClick={p.onRetry}>
        <RefreshCw />
        Yeniden dene
      </Button>
    );
  } else if (p.loading || p.phase === 'preparing') {
    title = 'Makine hazırlanıyor';
    text = 'Kafa sıfır noktasına gidiyor. Elinizi makineden uzak tutun.';
    action = (
      <Button className={big} disabled>
        <Loader2 className="animate-spin" />
        Hazırlanıyor…
      </Button>
    );
  } else if (p.phase === 'ready') {
    title = 'Başlamaya hazır';
    text = `${p.total || p.rowCount} taş dizilecek.`;
    action = (
      <Button className={big} onClick={p.onStart}>
        <Play />
        Başlat
      </Button>
    );
  } else if (p.phase === 'running') {
    title = 'Taş diziliyor';
    action = (
      <Button className={big} variant="secondary" onClick={p.onPause}>
        <Pause />
        Duraklat
      </Button>
    );
  } else if (p.phase === 'paused' && p.guiding) {
    title = 'Kumaşı lazere hizalayın';
  } else if (p.phase === 'paused') {
    title = p.notice?.tone === 'ask' ? 'Sizi bekliyor' : 'Duraklatıldı';
    action = (
      <Button className={big} onClick={p.onResume}>
        <Play />
        Devam et
      </Button>
    );
  } else if (p.phase === 'stopping') {
    title = 'Durduruluyor';
    text = 'Eldeki taş bitince kafa duracak.';
  } else if (p.rowCount === 0) {
    title = 'Dizilecek iş yok';
    text = 'Tasarım ekranında taşları seçip makineye gönderin.';
    action = (
      <Button className={big} asChild>
        <Link href="/">Tasarıma git</Link>
      </Button>
    );
  } else {
    title = p.phase === 'complete' ? 'İş bitti' : p.phase === 'error' ? 'İş durdu' : 'İş yüklenmeyi bekliyor';
    text = `${p.rowCount} taş. Hazırlarken kafa hareket eder, elinizi uzak tutun.`;
    action = (
      <Button className={big} onClick={p.onLoad} disabled={p.online === null}>
        <Upload />
        {p.phase === 'complete' ? 'Yeniden hazırla' : 'Makineyi hazırla'}
      </Button>
    );
  }

  return (
    <section className="space-y-3 p-4" aria-live="polite">
      <h2 className="text-lg font-semibold">{title}</h2>
      {text && <p className="text-sm text-muted-foreground">{text}</p>}
      {p.notice && (
        <div
          role={p.notice.tone === 'error' ? 'alert' : undefined}
          className={
            p.notice.tone === 'error'
              ? 'rounded-lg bg-red-500/15 p-3 text-sm text-red-200'
              : 'rounded-lg bg-amber-400/15 p-3 text-sm text-amber-100'
          }
        >
          {p.notice.text}
          {p.notice.glue && (
            <Button size="sm" variant="secondary" className="mt-3 w-full" onClick={p.onOpenGlue}>
              Yapıştırıcı sayacını aç
            </Button>
          )}
        </div>
      )}
      {inJob && p.total > 0 && (
        <div className="space-y-2">
          <div className="flex items-baseline justify-between">
            <span className="text-3xl font-semibold tabular-nums">
              {p.index}
              <span className="text-lg font-normal text-muted-foreground"> / {p.total} taş</span>
            </span>
            <span className="text-sm tabular-nums text-muted-foreground">%{pct}</span>
          </div>
          <Progress value={pct} className="h-2" aria-label="İlerleme" />
          {p.secondsPerStone !== null && p.index < p.total && (
            <p className="text-sm tabular-nums text-muted-foreground">
              Taş başına {p.secondsPerStone.toLocaleString('tr-TR', { maximumFractionDigits: 1 })} sn,{' '}
              {timeLeft(p.total - p.index, p.secondsPerStone)}
            </p>
          )}
        </div>
      )}
      {action}
    </section>
  );
}

/** Her durumda ekranda kalan durdurma düğmeleri. */
export function StopBar({
  phase,
  online,
  onStop,
  onEstop,
}: {
  phase: JobPhase;
  online: boolean | null;
  onStop: () => void;
  onEstop: () => void;
}) {
  const active = phase === 'running' || phase === 'paused' || phase === 'ready';
  return (
    <div className="grid shrink-0 grid-cols-[1fr_1.6fr] gap-2 border-t border-border bg-card p-4">
      <Button variant="secondary" className="h-14" disabled={!online || !active} onClick={onStop}>
        <Square />
        Durdur
      </Button>
      <Button variant="destructive" className="h-14 text-base font-semibold [&_svg]:size-5" disabled={!online} onClick={onEstop}>
        <OctagonAlert />
        Acil durdur
      </Button>
    </div>
  );
}
