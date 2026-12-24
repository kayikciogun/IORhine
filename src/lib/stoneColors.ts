/** Taş türlerinin renkleri; kumaşın camgöbeği çizgisinden ve kırmızı lazer işaretinden ayrılır. */
export const STONE_COLORS = [
  { hex: '#ef4444', name: 'Kırmızı' },
  { hex: '#f97316', name: 'Turuncu' },
  { hex: '#f59e0b', name: 'Amber' },
  { hex: '#84cc16', name: 'Limon' },
  { hex: '#22c55e', name: 'Yeşil' },
  { hex: '#06b6d4', name: 'Camgöbeği' },
  { hex: '#3b82f6', name: 'Mavi' },
  { hex: '#6366f1', name: 'Çivit' },
  { hex: '#a855f7', name: 'Mor' },
  { hex: '#ec4899', name: 'Pembe' },
] as const;

/** Kullanılmayan ilk renk; hepsi kullanıldıysa sıradan devam eder. */
export function nextStoneColor(used: string[]): string {
  return (STONE_COLORS.find((c) => !used.includes(c.hex)) ?? STONE_COLORS[used.length % STONE_COLORS.length]).hex;
}

/** "2,5" ya da "2.5" → 2.5; geçersizse null. */
export function parseMm(text: string): number | null {
  const n = Number(text.trim().replace(',', '.'));
  return text.trim() && Number.isFinite(n) && n > 0 && n <= 20 ? n : null;
}
