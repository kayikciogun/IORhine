'use client';

import { useEffect, useState } from 'react';
import AppHeader from '@/components/layout/AppHeader';
import { Button } from '@/components/ui/button';
import StoneList from '@/components/new-stone/StoneList';
import PhotoLabeler from '@/components/new-stone/PhotoLabeler';
import TeachPanel from '@/components/new-stone/TeachPanel';
import { getStoneModel, type StoneInfo, type StoneModelState } from '@/lib/runtimeClient';

export default function NewStonePage() {
  const [stone, setStone] = useState<StoneInfo | null>(null);
  const [model, setModel] = useState<StoneModelState | null>(null);
  const open = stone !== null;
  const running = model?.phase === 'running';

  useEffect(() => {
    if (!open) return;
    let live = true;
    const load = () => getStoneModel().then((m) => live && setModel(m), () => undefined);
    void load();
    const t = running ? setInterval(load, 2000) : undefined;
    return () => {
      live = false;
      clearInterval(t);
    };
  }, [open, running]);

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-background">
      <AppHeader>
        {stone && (
          <>
            <span className="truncate text-sm font-medium">{stone.name}</span>
            <Button variant="outline" size="sm" onClick={() => setStone(null)}>
              Taş listesi
            </Button>
          </>
        )}
      </AppHeader>
      <main className="flex min-h-0 flex-1 flex-col md:flex-row">
        {stone ? (
          <>
            <PhotoLabeler key={stone.id} stone={stone} onSaved={setStone} />
            <TeachPanel stone={stone} model={model} onModel={setModel} />
          </>
        ) : (
          <StoneList onOpen={setStone} />
        )}
      </main>
    </div>
  );
}
