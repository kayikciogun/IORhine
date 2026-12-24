'use client';

import { useCallback, useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { getDefaultRuntimeClientConfig } from '@/lib/runtimeClient';

const FIELDS = [
  { key: 'kl_dot_s', label: 'Damla süresi (s)', step: 0.01 },
  { key: 'kl_needle_gap', label: 'İğne yüksekliği (mm)', step: 0.1 },
  { key: 'kl_needle_dx', label: 'İğne payı, sağa (mm)', step: 0.1 },
  { key: 'kl_needle_dy', label: 'İğne payı, öne (mm)', step: 0.1 },
  { key: 'kl_syringe_dots', label: 'Şırıngadaki damla', step: 10 },
  { key: 'kl_laser_dx', label: 'Lazer payı, sağa (mm)', step: 0.1 },
  { key: 'kl_laser_dy', label: 'Lazer payı, arkaya (mm)', step: 0.1 },
] as const;

type Key = (typeof FIELDS)[number]['key'];
interface Status {
  enabled: boolean;
  config: Record<Key, number>;
  last_dot: [number, number] | null;
}

/** Yapıştırıcı şırıngası: damla dene, iğnenin vantuza göre yerini düzelt. */
export default function DispenserPanel({ onLog }: { onLog: (msg: string) => void }) {
  const base = getDefaultRuntimeClientConfig().restBaseUrl;
  const [st, setSt] = useState<Status | null>(null);
  const [form, setForm] = useState<Partial<Record<Key, string>>>({});
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const call = useCallback(
    async (path = '', method = 'GET', body?: unknown): Promise<Status> => {
      const res = await fetch(`${base}/api/dispenser${path}`, {
        method,
        headers: body ? { 'Content-Type': 'application/json' } : undefined,
        body: body ? JSON.stringify(body) : undefined,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        const d = (data as { detail?: unknown }).detail;
        throw new Error(typeof d === 'string' ? d : `Şırınga isteği başarısız (${res.status})`);
      }
      return data as Status;
    },
    [base],
  );

  useEffect(() => {
    call().then(setSt).catch(() => setSt(null));
  }, [call]);

  if (!st?.enabled) return null;

  const run = async (label: string, fn: () => Promise<Status>) => {
    setBusy(true);
    setMsg(null);
    try {
      setSt(await fn());
      setMsg(label);
      onLog(label);
    } catch (e) {
      setMsg(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const changed = Object.fromEntries(
    Object.entries(form)
      .map(([k, v]) => [k, Number(v.replace(',', '.'))] as const)
      .filter(([, v]) => Number.isFinite(v)),
  );

  return (
    <div className="space-y-2 mb-3">
      <p className="text-xs font-medium text-foreground/80">Yapıştırıcı şırıngası</p>
      <div className="grid grid-cols-2 gap-2">
        {FIELDS.map(({ key, label, step }) => (
          <div key={key}>
            <Label htmlFor={key} className="text-xs text-muted-foreground">
              {label}
            </Label>
            <Input
              id={key}
              type="number"
              step={step}
              className="h-8 text-xs"
              value={form[key] ?? String(st.config[key])}
              onChange={(e) => setForm((f) => ({ ...f, [key]: e.target.value }))}
            />
          </div>
        ))}
      </div>
      <div className="flex flex-wrap gap-2">
        <Button
          size="sm"
          className="h-8 text-xs"
          disabled={busy || Object.keys(changed).length === 0}
          onClick={() =>
            run('Şırınga ayarı kaydedildi', async () => {
              const next = await call('', 'PUT', changed);
              setForm({});
              return next;
            })
          }
        >
          Kaydet
        </Button>
        <Button
          size="sm"
          variant="outline"
          className="h-8 text-xs"
          disabled={busy}
          onClick={() => run('Karta 5 damla bırakıldı', () => call('/test', 'POST', { dots: 5 }))}
        >
          Damla dene
        </Button>
        <Button
          size="sm"
          variant="outline"
          className="h-8 text-xs"
          disabled={busy || !st.last_dot}
          onClick={() => run('Vantuz son damlanın üstünde', () => call('/show', 'POST', { tool: 'nozzle' }))}
        >
          Vantuzu göster
        </Button>
        <Button
          size="sm"
          variant="outline"
          className="h-8 text-xs"
          disabled={busy || !st.last_dot}
          onClick={() => run('Lazer son damlanın üstünde', () => call('/show', 'POST', { tool: 'laser' }))}
        >
          Lazeri göster
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        Makine önce sıfırlanır, sonra hareket eder. Vantuz damlanın tam üstüne gelmiyorsa: damla sağda
        kaldıysa sağa payını, önde kaldıysa öne payını o kadar artır. Artının ortası damlanın solunda kalıyorsa
        lazerin sağa payını, önünde kalıyorsa arkaya payını o kadar azalt.
      </p>
      {msg && <p className="text-xs text-foreground/80">{msg}</p>}
    </div>
  );
}
