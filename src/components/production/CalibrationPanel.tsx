'use client';

import { useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import type { CalibrationSummary } from '@/types/runtime';
import { getDefaultRuntimeClientConfig } from '@/lib/runtimeClient';

interface Props {
  summary: CalibrationSummary | null;
  onRefresh: () => void;
}

const BOARD_CORNERS = [
  ['robot_top_left', 'Sol-üst köşe'],
  ['robot_top_right', 'Sağ-üst köşe'],
  ['robot_bottom_left', 'Sol-alt köşe'],
] as const;
type BoardCorner = (typeof BOARD_CORNERS)[number][0];

export default function CalibrationPanel({ summary, onRefresh }: Props) {
  const [fabricDx, setFabricDx] = useState('0');
  const [fabricDy, setFabricDy] = useState('0');
  const [glueOx, setGlueOx] = useState('0');
  const [glueOy, setGlueOy] = useState('0');
  const [glueZ, setGlueZ] = useState('0.5');
  const [glueCellSize, setGlueCellSize] = useState('20');
  const [chessCols, setChessCols] = useState('9');
  const [chessRows, setChessRows] = useState('6');
  const [squareMm, setSquareMm] = useState('20');
  const [boardMm, setBoardMm] = useState('0');
  const [boardPoints, setBoardPoints] = useState<Record<BoardCorner, [string, string]>>({
    robot_top_left: ['', ''],
    robot_top_right: ['', ''],
    robot_bottom_left: ['', ''],
  });
  const [msg, setMsg] = useState<string | null>(null);
  const [homoLoading, setHomoLoading] = useState(false);

  const base = getDefaultRuntimeClientConfig().restBaseUrl;

  async function post(path: string, body?: unknown) {
    const res = await fetch(`${base}${path}`, {
      method: 'POST',
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!res.ok) {
      // Hata durumunda onRefresh çağırma (P1-17): hata mesajı kaybolur.
      const err = await res.json().catch(() => ({}));
      const detail = (err as { detail?: string }).detail;
      throw new Error(detail ?? `${path} failed (${res.status})`);
    }
    // Başarılı POST sonrası refresh + JSON parse (204 No Content'i güvenli atla).
    onRefresh();
    if (res.status === 204 || res.headers.get('content-length') === '0') {
      return {};
    }
    const text = await res.text();
    return text ? JSON.parse(text) : {};
  }

  async function calibrateHomography() {
    setMsg(null);
    const points: Partial<Record<BoardCorner, [number, number]>> = {};
    for (const [key, label] of BOARD_CORNERS) {
      const [x, y] = boardPoints[key].map((v) => (v.trim() ? Number(v.replace(',', '.')) : NaN));
      if (!Number.isFinite(x) || !Number.isFinite(y)) {
        setMsg(`${label} için robot X ve Y değerini girin`);
        return;
      }
      points[key] = [x, y];
    }
    setHomoLoading(true);
    try {
      const data = await post('/api/calibration/homography', {
        chessboard_cols: parseInt(chessCols, 10),
        chessboard_rows: parseInt(chessRows, 10),
        square_size_mm: Number(squareMm.replace(',', '.')),
        board_mm: Number(boardMm.replace(',', '.')) || 0,
        ...points,
      });
      const err = (data as { reprojection_error_mm?: number }).reprojection_error_mm;
      const hidden = (data as { tray_hidden_mm?: number }).tray_hidden_mm ?? 0;
      setMsg(
        (err != null
          ? `Kamera konumu kaydedildi (ortalama hata: ${err.toFixed(3)} mm)`
          : 'Kamera konumu kaydedildi') +
          (hidden > 2
            ? `. Dikkat: kamera tepsinin kenarından ${hidden} mm göremiyor; uzun kenarını tepsinin uzununa çevirin`
            : ''),
      );
    } catch (e) {
      setMsg(String(e));
    } finally {
      setHomoLoading(false);
    }
  }

  return (
    <div className="space-y-3 text-xs">
      {summary && (
        <ul className="text-muted-foreground space-y-0.5">
          <li>Yapışkan ızgarası: {summary.glue_sheet ? '✓' : '—'}</li>
          <li>Kumaş yeri: {summary.fabric_offset ? '✓' : '—'}</li>
          <li>Kamera konumu: {summary.homography ? '✓' : '—'}</li>
        </ul>
      )}

      <p className="text-xs text-muted-foreground leading-snug">
        Taşın yeri her zaman kamerayla bulunur. Yapışkan ızgarası yalnız eski, yapışkan levhalı makinede kullanılır:
        sol alt köşesini başlangıç olarak kaydedin.
      </p>

      <p className="text-xs font-medium text-foreground/80">Yapışkan ızgarası (1→2→3…)</p>
      <div className="grid grid-cols-3 gap-2">
        <div>
          <Label className="text-xs">Başlangıç X</Label>
          <Input className="h-8 text-xs" value={glueOx} onChange={(e) => setGlueOx(e.target.value)} />
        </div>
        <div>
          <Label className="text-xs">Başlangıç Y</Label>
          <Input className="h-8 text-xs" value={glueOy} onChange={(e) => setGlueOy(e.target.value)} />
        </div>
        <div>
          <Label className="text-xs">Yükseklik Z</Label>
          <Input className="h-8 text-xs" value={glueZ} onChange={(e) => setGlueZ(e.target.value)} />
        </div>
        <div>
          <Label className="text-xs">Karo boyu (mm)</Label>
          <Input
            className="h-8 text-xs"
            type="number"
            value={glueCellSize}
            onChange={(e) => setGlueCellSize(e.target.value)}
          />
        </div>
      </div>
      <Button
        size="sm"
        className="h-8 text-xs w-full"
        onClick={() =>
          post('/api/calibration/glue_sheet', {
            origin_x: parseFloat(glueOx),
            origin_y: parseFloat(glueOy),
            z: parseFloat(glueZ),
            cell_size: parseFloat(glueCellSize) || 20,
          })
            .then(() => setMsg('Yapışkan ızgarası kaydedildi'))
            .catch((e) => setMsg(String(e)))
        }
      >
        Yapışkan ızgarası kaydet
      </Button>

      <p className="text-xs font-medium text-foreground/80">Kumaş</p>
      <div className="grid grid-cols-2 gap-2">
        <div>
          <Label className="text-xs">Sağa (mm)</Label>
          <Input className="h-8 text-xs" value={fabricDx} onChange={(e) => setFabricDx(e.target.value)} />
        </div>
        <div>
          <Label className="text-xs">Arkaya (mm)</Label>
          <Input className="h-8 text-xs" value={fabricDy} onChange={(e) => setFabricDy(e.target.value)} />
        </div>
      </div>
      <Button
        size="sm"
        className="h-8 text-xs w-full"
        onClick={() =>
          post('/api/calibration/fabric', {
            dx: parseFloat(fabricDx),
            dy: parseFloat(fabricDy),
          })
            .then(() => setMsg('Kumaş yeri kaydedildi'))
            .catch((e) => setMsg(String(e)))
        }
      >
        Kumaş yeri kaydet
      </Button>

      <p className="text-xs font-medium text-foreground/80">Kamera konumu (tepsi)</p>
      <div className="grid grid-cols-3 gap-2">
        <div>
          <Label className="text-xs">İç köşe (sütun)</Label>
          <Input className="h-8 text-xs" value={chessCols} onChange={(e) => setChessCols(e.target.value)} />
        </div>
        <div>
          <Label className="text-xs">İç köşe (satır)</Label>
          <Input className="h-8 text-xs" value={chessRows} onChange={(e) => setChessRows(e.target.value)} />
        </div>
        <div>
          <Label className="text-xs">Kare (mm)</Label>
          <Input className="h-8 text-xs" value={squareMm} onChange={(e) => setSquareMm(e.target.value)} />
        </div>
        <div className="col-span-3">
          <Label className="text-xs">Tahtanın kalınlığı (mm)</Label>
          <Input
            className="h-8 text-xs"
            inputMode="decimal"
            value={boardMm}
            onChange={(e) => setBoardMm(e.target.value)}
          />
          <p className="mt-1 text-xs text-muted-foreground">
            Tepsi tabanından tahtanın üst yüzüne kadar. Taşın yeri buna göre düzeltilir.
          </p>
        </div>
      </div>
      <p className="text-xs text-muted-foreground leading-snug">
        Nozülü jog ile tahtanın üç iç köşesine götürüp okunan robot X / Y değerlerini (mm) yazın.
        Köşe adları kamera görüntüsüne göredir. Sonra kafayı kameranın önünden çekin.
      </p>
      {BOARD_CORNERS.map(([key, label]) => (
        <div key={key} className="grid grid-cols-3 gap-2 items-center">
          <Label className="text-xs">{label}</Label>
          {([0, 1] as const).map((axis) => (
            <Input
              key={axis}
              className="h-8 text-xs"
              inputMode="decimal"
              placeholder={axis === 0 ? 'X' : 'Y'}
              aria-label={`${label} robot ${axis === 0 ? 'X' : 'Y'}`}
              value={boardPoints[key][axis]}
              onChange={(e) => {
                const v = e.target.value;
                setBoardPoints((prev) => ({
                  ...prev,
                  [key]: axis === 0 ? [v, prev[key][1]] : [prev[key][0], v],
                }));
              }}
            />
          ))}
        </div>
      ))}
      <Button
        size="sm"
        variant="secondary"
        className="h-8 text-xs w-full"
        disabled={homoLoading}
        onClick={calibrateHomography}
      >
        {homoLoading ? 'Kalibre ediliyor…' : 'Kamera konumunu hesapla'}
      </Button>

      {msg && <p className="text-xs text-muted-foreground">{msg}</p>}
    </div>
  );
}
