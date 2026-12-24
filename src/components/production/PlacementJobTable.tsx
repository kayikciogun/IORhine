'use client';

import { useEffect, useRef } from 'react';
import type { JobPhase, PlacementCsvRow } from '@/types/runtime';
import { cn } from '@/lib/utils';

interface Props {
  rows: PlacementCsvRow[];
  activeIndex: number;
  phase: JobPhase;
}

/** Dizilecek taşların sırası. Sıradaki taş listenin içinde görünür tutulur. */
export default function PlacementJobTable({ rows, activeIndex, phase }: Props) {
  const boxRef = useRef<HTMLDivElement>(null);
  const activeRef = useRef<HTMLTableRowElement>(null);
  const inJob = phase === 'running' || phase === 'paused' || phase === 'ready';

  // scrollIntoView bütün paneli de kaydırıp ana düğmeyi gözden kaçırıyordu; yalnız liste kaysın.
  useEffect(() => {
    const box = boxRef.current;
    const row = activeRef.current;
    if (!inJob || !box || !row) return;
    box.scrollTo({ top: row.offsetTop - box.clientHeight / 2, behavior: 'smooth' });
  }, [activeIndex, inJob]);

  if (!rows.length) {
    return <p className="text-sm text-muted-foreground">Tasarım ekranında taşları seçip makineye gönderin.</p>;
  }

  return (
    <div ref={boxRef} className="relative max-h-72 overflow-y-auto">
      <table className="w-full text-sm" aria-label={`Yerleştirme listesi, ${rows.length} taş`}>
        <thead className="sticky top-0 z-10 bg-card text-left text-muted-foreground">
          <tr>
            <th className="py-2 pl-2 font-normal">Sıra</th>
            <th className="py-2 font-normal">Taş</th>
            <th className="py-2 text-right font-normal">X</th>
            <th className="py-2 text-right font-normal">Y</th>
            <th className="py-2 pr-2 text-right font-normal">Açı</th>
          </tr>
        </thead>
        <tbody className="tabular-nums">
          {rows.map((row, i) => {
            const active = inJob && i === activeIndex;
            const done = phase === 'complete' || (inJob && i < activeIndex);
            return (
              <tr
                key={`${row.id}-${row.shape_id}`}
                ref={active ? activeRef : undefined}
                aria-current={active ? 'step' : undefined}
                className={cn(active && 'bg-primary/20 font-medium', done && 'text-muted-foreground')}
              >
                <td className="rounded-l-md py-1.5 pl-2">
                  {i + 1}
                  {done && <span className="ml-1.5 text-emerald-400" aria-label="kondu">✓</span>}
                </td>
                <td className="max-w-[7rem] truncate py-1.5" title={row.stone_type}>
                  {row.stone_type}
                </td>
                <td className="py-1.5 text-right">{row.target_x.toFixed(1)}</td>
                <td className="py-1.5 text-right">{row.target_y.toFixed(1)}</td>
                <td className="rounded-r-md py-1.5 pr-2 text-right">{row.target_angle.toFixed(0)}°</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
