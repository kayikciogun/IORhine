'use client';

import { memo } from 'react';
import { PHASE_LABELS, type RuntimeEvent } from '@/types/runtime';

interface LogEntry {
  id: number;
  ts: Date;
  text: string;
}

interface Props {
  entries: LogEntry[];
}

// P2-B13: virtualization-lite — son 200 entry'i render et (parent zaten
// slice(-200) yapıyor ama burada da cap). React.memo ile gereksiz re-render
// önlenir; key'ten ``i`` çıkarıldı (id+ts zaten unique).
function EventLogImpl({ entries }: Props) {
  const visible = entries.slice(-200);
  return (
    <div className="rounded-md border border-border bg-muted/20 p-2 text-xs font-mono space-y-0.5">
      {visible.length === 0 && (
        <p className="text-muted-foreground">Henüz olay yok.</p>
      )}
      {visible.map((e) => (
        <div key={`${e.id}-${e.ts.getTime()}`} className="text-foreground/90">
          <span className="text-muted-foreground">
            {e.ts.toLocaleTimeString()}{' '}
          </span>
          {e.text}
        </div>
      ))}
    </div>
  );
}

const EventLog = memo(EventLogImpl);
export default EventLog;

export function runtimeEventToLogText(ev: RuntimeEvent): string {
  switch (ev.evt) {
    case 'state':
      return `Durum: ${PHASE_LABELS[ev.data.phase]} (${ev.data.i}/${ev.data.total})`;
    case 'placed':
      return `${ev.data.i}. taş kondu (${(ev.data.took_ms / 1000).toFixed(1)} sn)`;
    case 'error':
      return `Hata: ${ev.data.msg} [${ev.data.code}]`;
    case 'operator_feed_required':
      if (ev.data?.reason === 'wrong_size' && ev.data.seen && ev.data.want) {
        const mm = (v: [number, number]) => `${v[0]} × ${v[1]} mm`.replaceAll('.', ',');
        return `Tepsideki taş çizimdekine uymuyor: görülen ${mm(ev.data.seen)}, beklenen ${mm(ev.data.want)}. Doğru taşı dökün, sonra devam edin`;
      }
      return 'Tepside alınacak düz taş yok: taş dök, sonra devam et';
    case 'stone_load_required': {
      const { stone_type, count, thickness, change } = ev.data;
      const dose = `hazneye ${count} adet “${stone_type}” (${thickness} mm) dök`;
      return change ? `Taş türü değişti: tepsi ve haznede kalanı al, ${dose}, sonra devam et` : `Başlarken ${dose}`;
    }
    case 'fabric_guide':
      return `Lazer ${ev.data.step + 1}. referansta (${ev.data.piece}. kumaş)`;
    case 'fabric_not_ready':
      return 'Başlamadan önce bütün referans noktalarını gösterin: kısa basın';
    case 'piece_done':
      return `${ev.data.piece}. kumaş bitti. Kumaşı alın, lazer sıradakini bekliyor`;
    case 'glue_cell':
      return `Yapıştırıcı ${ev.data.cell} → (${ev.data.x.toFixed(1)}, ${ev.data.y.toFixed(1)})`;
    case 'glue_sheet_exhausted':
      return 'Yapıştırıcı bitti: şırıngayı ya da levhayı değiştir, sayacı sıfırla, devam et';
    case 'job_complete':
      return 'İş bitti';
    case 'ai_status': {
      const s = ev.data.status;
      if (s === 'loading') return 'AI: model yükleniyor…';
      if (s === 'warming_up') return 'AI: model derleniyor (ilk açılış)…';
      if (s === 'ready') return 'AI: hazır';
      if (s === 'error') return 'AI: yükleme hatası';
      if (s === 'orientation_ready') return 'AI: düz/ters modeli hazır';
      return `AI: ${s}`;
    }
    default:
      return JSON.stringify(ev);
  }
}
