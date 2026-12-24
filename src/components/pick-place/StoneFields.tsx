'use client';

import { Check } from 'lucide-react';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { STONE_COLORS } from '@/lib/stoneColors';

export interface StoneDraft {
  name: string;
  color: string;
  thickness: string;
}

/** Taş adı, kalınlığı ve rengi: yeni taş ve düzenleme aynı alanları kullanır. */
export default function StoneFields({
  id,
  value,
  onChange,
}: {
  id: string;
  value: StoneDraft;
  onChange: (next: StoneDraft) => void;
}) {
  return (
    <div className="space-y-3">
      <div className="grid grid-cols-[1fr_7rem] gap-3">
        <div>
          <Label htmlFor={`${id}-name`} className="mb-1 block text-xs text-muted-foreground">
            Taş adı
          </Label>
          <Input
            id={`${id}-name`}
            className="h-9"
            value={value.name}
            onChange={(e) => onChange({ ...value, name: e.target.value })}
          />
        </div>
        <div>
          <Label htmlFor={`${id}-mm`} className="mb-1 block text-xs text-muted-foreground">
            Kalınlık (mm)
          </Label>
          <Input
            id={`${id}-mm`}
            className="h-9"
            inputMode="decimal"
            value={value.thickness}
            onChange={(e) => onChange({ ...value, thickness: e.target.value })}
          />
        </div>
      </div>
      <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label="Taş rengi">
        {STONE_COLORS.map((c) => (
          <button
            key={c.hex}
            type="button"
            role="radio"
            aria-checked={value.color === c.hex}
            aria-label={c.name}
            title={c.name}
            onClick={() => onChange({ ...value, color: c.hex })}
            className="flex h-8 w-8 items-center justify-center rounded-md focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-popover"
            style={{ backgroundColor: c.hex }}
          >
            {value.color === c.hex && <Check className="h-4 w-4 text-black" strokeWidth={3} aria-hidden />}
          </button>
        ))}
      </div>
    </div>
  );
}
