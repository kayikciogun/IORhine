'use client';

import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Progress } from '@/components/ui/progress';
import {
  stoneModelAction,
  trainStoneModel,
  type StoneInfo,
  type StoneModelState,
  type StoneScore,
} from '@/lib/runtimeClient';

interface Props {
  stone: StoneInfo;
  model: StoneModelState | null;
  onModel: (m: StoneModelState) => void;
}

const pct = (v: number | null | undefined) => (v == null ? 'yok' : `%${v}`);

function Compare({ title, now, next }: { title: string; now?: StoneScore | null; next: StoneScore }) {
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="text-left text-muted-foreground">
          <th className="py-1 font-medium text-foreground">{title}</th>
          <th className="py-1 text-right font-normal">Şimdiki</th>
          <th className="py-1 text-right font-normal">Yeni</th>
        </tr>
      </thead>
      <tbody className="tabular-nums">
        <tr>
          <td className="py-1 text-muted-foreground">Düz taşı bulma</td>
          <td className="py-1 text-right">{pct(now?.found)}</td>
          <td className="py-1 text-right font-medium">{pct(next.found)}</td>
        </tr>
        <tr>
          <td className="py-1 text-muted-foreground">Yanlış seçim</td>
          <td className="py-1 text-right">{pct(now?.wrong)}</td>
          <td className="py-1 text-right font-medium">{pct(next.wrong)}</td>
        </tr>
      </tbody>
    </table>
  );
}

function Count({ label, value, target }: { label: string; value: number; target: number }) {
  return (
    <div className="space-y-1.5">
      <div className="flex justify-between text-sm">
        <span>{label}</span>
        <span className="tabular-nums text-muted-foreground">
          {value} / {target}
        </span>
      </div>
      <Progress value={Math.min(100, (100 * value) / target)} className="h-1.5" aria-label={label} />
    </div>
  );
}

/** Kaç örnek oldu, öğret, karşılaştır, kullan. */
export default function TeachPanel({ stone, model, onModel }: Props) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = async (job: () => Promise<StoneModelState>) => {
    setBusy(true);
    setError(null);
    try {
      onModel(await job());
    } catch (e) {
      setError(e instanceof TypeError ? 'Makine programına ulaşılamıyor.' : e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const running = model?.phase === 'running';
  const result = model?.phase === 'done' ? model.result : null;
  const waiting = !!result && !model?.in_use;
  const worse = (now?: StoneScore | null, next?: StoneScore | null) =>
    !!now && !!next && ((next.found ?? 0) < (now.found ?? 0) || (next.wrong ?? 0) > (now.wrong ?? 0));
  const slipped =
    waiting && (worse(result.current?.stones, result.new.stones) || worse(result.current?.old_stones, result.new.old_stones));

  return (
    <aside className="flex w-full shrink-0 flex-col gap-6 overflow-y-auto border-l border-border bg-card p-5 md:w-80">
      <div className="space-y-4">
        <Count label="Düz" value={stone.up} target={stone.target} />
        <Count label="Ters" value={stone.down} target={stone.target} />
        <p className="text-sm text-muted-foreground">
          {stone.ready
            ? 'Örnekler yeterli. Daha fazlası sonucu iyileştirir.'
            : `${stone.photos} fotoğraf var. En az 5 fotoğraf çekin, her seferinde taşları karıştırın.`}
        </p>
      </div>

      {running && model && (
        <div className="space-y-2" aria-live="polite">
          <p className="text-sm font-medium">{model.message || 'Öğreniyor'}</p>
          <Progress value={(100 * model.epoch) / Math.max(1, model.epochs)} className="h-1.5" aria-label="Eğitim" />
          <p className="text-sm text-muted-foreground">
            Tur {model.epoch} / {model.epochs}. Bu sırada makine iş başlatmaz.
          </p>
        </div>
      )}

      {result && (
        <div className="space-y-4 border-t border-border pt-5">
          <p className="text-sm font-medium">
            {model?.in_use ? 'Makine yeni modeli kullanıyor' : 'Yeni model hazır'}
          </p>
          <Compare title="Öğretilen taşlar" now={result.current?.stones} next={result.new.stones} />
          {result.new.old_stones && (
            <Compare title="Eski taşlar" now={result.current?.old_stones} next={result.new.old_stones} />
          )}
          {slipped && (
            <p className="text-sm text-amber-400">
              Yeni model bazı sayılarda şimdikinden kötü. Daha çok fotoğraf ekleyip yeniden öğretin.
            </p>
          )}
          <p className="text-sm text-muted-foreground">Eğitimde görmediği fotoğraflarla ölçüldü.</p>
        </div>
      )}

      {(error || model?.phase === 'error') && (
        <p role="alert" className="text-sm text-red-400">{error ?? model?.message}</p>
      )}

      <div className="mt-auto flex flex-col gap-2">
        {running ? (
          <Button variant="outline" disabled={busy} onClick={() => run(() => stoneModelAction('cancel'))}>
            Eğitimi iptal et
          </Button>
        ) : (
          <>
            {waiting && (
              <Button
                variant={slipped ? 'outline' : 'default'}
                disabled={busy}
                onClick={() => run(() => stoneModelAction('use'))}
              >
                {busy ? 'Yükleniyor' : 'Yeni modeli kullan'}
              </Button>
            )}
            <Button
              variant={waiting ? 'outline' : 'default'}
              disabled={busy || !stone.ready}
              onClick={() => run(() => trainStoneModel(stone.id))}
            >
              {result ? 'Yeniden öğret' : 'Öğret'}
            </Button>
            {model?.can_undo && (
              <Button variant="ghost" disabled={busy} onClick={() => run(() => stoneModelAction('undo'))}>
                Önceki modele dön
              </Button>
            )}
          </>
        )}
      </div>
    </aside>
  );
}
