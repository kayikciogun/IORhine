'use client';

import { useCallback, useEffect, useState } from 'react';
import { ChevronRight, Trash2 } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/components/ui/alert-dialog';
import { createStone, deleteStone, listStones, type StoneInfo } from '@/lib/runtimeClient';

const text = (e: unknown) => (e instanceof TypeError ? 'Makine programına ulaşılamıyor.' : e instanceof Error ? e.message : String(e));

/** Ad ver ya da kayıtlı taşla devam et. */
export default function StoneList({ onOpen }: { onOpen: (s: StoneInfo) => void }) {
  const [stones, setStones] = useState<StoneInfo[]>([]);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [doomed, setDoomed] = useState<StoneInfo | null>(null);

  const refresh = useCallback(() => listStones().then(setStones, (e) => setError(text(e))), []);
  useEffect(() => void refresh(), [refresh]);

  const run = async (job: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await job();
    } catch (e) {
      setError(text(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto w-full max-w-lg space-y-8 overflow-y-auto px-4 py-10">
      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault();
          void run(async () => onOpen(await createStone(name)));
        }}
      >
        <h1 className="text-lg font-semibold">Makineye yeni taş öğret</h1>
        <p className="text-sm text-muted-foreground">
          Taşları tepsiye karışık dökün, fotoğraf çekin, hangisi düz hangisi ters gösterin.
        </p>
        <div className="flex gap-2">
          <Input
            aria-label="Taşın adı"
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Taşın adı, örneğin Oval siyah"
            maxLength={120}
            autoFocus
          />
          <Button type="submit" disabled={busy || !name.trim()}>
            Başla
          </Button>
        </div>
        {error && <p role="alert" className="text-sm text-red-400">{error}</p>}
      </form>

      {stones.length > 0 && (
        <section className="space-y-2">
          <h2 className="text-sm font-medium text-muted-foreground">Kayıtlı taşlar</h2>
          <ul className="divide-y divide-border rounded-lg border border-border">
            {stones.map((s) => (
              <li key={s.id} className="flex items-center">
                <button
                  type="button"
                  className="flex min-w-0 flex-1 items-center gap-3 px-4 py-3 text-left hover:bg-muted/40 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                  onClick={() => onOpen(s)}
                >
                  <span className="min-w-0 flex-1 truncate text-sm font-medium">{s.name}</span>
                  <span className="text-sm tabular-nums text-muted-foreground">
                    {s.up} düz, {s.down} ters
                  </span>
                  <ChevronRight className="h-4 w-4 text-muted-foreground" aria-hidden />
                </button>
                <Button variant="ghost" size="icon" aria-label={`${s.name} taşını sil`} onClick={() => setDoomed(s)}>
                  <Trash2 className="h-4 w-4" />
                </Button>
              </li>
            ))}
          </ul>
        </section>
      )}

      <AlertDialog open={doomed !== null} onOpenChange={(open) => !open && setDoomed(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>«{doomed?.name}» silinsin mi?</AlertDialogTitle>
            <AlertDialogDescription>
              {doomed?.photos} fotoğraf ve işaretleri kalıcı olarak silinir. Makinenin şimdi kullandığı model değişmez.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Vazgeç</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                const s = doomed;
                if (s) void run(async () => { await deleteStone(s.id); await refresh(); });
              }}
            >
              Sil
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
