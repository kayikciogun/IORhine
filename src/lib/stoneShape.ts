import type * as THREE from 'three';
import { convexHull, minBoundingRect, type Point2D } from '@/Utils/contourAngle';
import { collectPaths, contourFamily, JOIN_MM } from '@/lib/fabricContour';

/** Kaç derecede bir aynı görünür: 0 yuvarlak, 90 kare, 180 navet, 360 damla. */
export type StonePeriod = 0 | 90 | 180 | 360;

export interface StoneShape {
  /** Taşın ağırlık merkezi: taş dönse de taş üzerindeki yeri değişmez. */
  x: number;
  y: number;
  /** Boy ve en, mm. */
  length: number;
  width: number;
  /** Uzun eksenin açısı; yönlü taşta uzun kuyruğa doğru. ``period`` içinde. */
  angle: number;
  period: StonePeriod;
}

export interface Stone {
  /** Taşı oluşturan çizgiler: çoklu çizgi parçalara bölünür, taş yine tektir. */
  ids: string[];
  points: Point2D[];
  shape: StoneShape;
}

const near = (a: Point2D, b: Point2D) => Math.hypot(a.x - b.x, a.y - b.y) <= JOIN_MM;

/** Kapalı çokgeni çevresi boyunca eşit aralıklı ``n`` noktaya indir. */
function resample(poly: Point2D[], n: number): Point2D[] {
  const side = poly.map((p, i) => {
    const q = poly[(i + 1) % poly.length];
    return Math.hypot(q.x - p.x, q.y - p.y);
  });
  const step = side.reduce((a, b) => a + b, 0) / n;
  const out: Point2D[] = [];
  let i = 0;
  let before = 0;
  for (let k = 0; k < n; k++) {
    while (i < poly.length - 1 && before + side[i] < k * step) before += side[i++];
    const t = side[i] ? (k * step - before) / side[i] : 0;
    const q = poly[(i + 1) % poly.length];
    out.push({ x: poly[i].x + (q.x - poly[i].x) * t, y: poly[i].y + (q.y - poly[i].y) * t });
  }
  return out;
}

function distanceToPolygon(p: Point2D, poly: Point2D[]): number {
  let best = Infinity;
  for (let i = 0; i < poly.length; i++) {
    const a = poly[i];
    const b = poly[(i + 1) % poly.length];
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const len = dx * dx + dy * dy;
    const t = len ? Math.min(1, Math.max(0, ((p.x - a.x) * dx + (p.y - a.y) * dy) / len)) : 0;
    best = Math.min(best, Math.hypot(p.x - a.x - t * dx, p.y - a.y - t * dy));
  }
  return best;
}

export function measureStone(points: Point2D[]): StoneShape {
  const hull = convexHull(points);
  const box = minBoundingRect(hull);
  const boxDeg = (box.angle * 180) / Math.PI;
  const wrap = (a: number, period: number) => Math.round((((a % period) + period) % period) * 100) / 100;
  const size = { length: box.width, width: box.height };
  if (hull.length < 3 || box.height < 1e-6) {
    const mid = (f: (p: Point2D) => number) => (Math.min(...hull.map(f)) + Math.max(...hull.map(f))) / 2;
    return { x: mid((p) => p.x), y: mid((p) => p.y), ...size, angle: wrap(boxDeg, 180), period: 180 };
  }

  // Alan üzerinden: merkez, sonra uzun eksen. Kamera tarafı da aynısını yapar (contour_geometry.py).
  // En küçük dikdörtgen eksen için kullanılamaz: damlada düz kenara oturur, 25° yanıltır.
  const triangles = hull.slice(2).map((r, i) => {
    const [p, q] = [hull[0], hull[i + 1]];
    return { area: ((q.x - p.x) * (r.y - p.y) - (q.y - p.y) * (r.x - p.x)) / 2, at: [p, q, r] };
  });
  const area = triangles.reduce((sum, t) => sum + t.area, 0);
  const mean3 = (f: (p: Point2D) => number) =>
    triangles.reduce((sum, t) => sum + (t.area * (f(t.at[0]) + f(t.at[1]) + f(t.at[2]))) / 3, 0) / area;
  const g = { x: mean3((p) => p.x), y: mean3((p) => p.y) };
  const second = (f: (p: Point2D) => number, h: (p: Point2D) => number) =>
    triangles.reduce((sum, t) => {
      const [a, b] = [t.at.map(f), t.at.map(h)];
      const cross = (a[0] + a[1] + a[2]) * (b[0] + b[1] + b[2]);
      return sum + (t.area * (cross + a[0] * b[0] + a[1] * b[1] + a[2] * b[2])) / 12;
    }, 0) / area;
  const [fx, fy] = [(p: Point2D) => p.x - g.x, (p: Point2D) => p.y - g.y];
  const [xx, yy, xy] = [second(fx, fx), second(fy, fy), second(fx, fy)];
  const axis = Math.atan2(2 * xy, xx - yy) / 2;
  const axisDeg = (axis * 180) / Math.PI;
  const base = { ...g, ...size };

  const rim = resample(hull, 72);
  const radii = rim.map((p) => Math.hypot(p.x - g.x, p.y - g.y));
  const mean = radii.reduce((a, b) => a + b, 0) / radii.length;
  if (radii.every((r) => Math.abs(r - mean) < 0.04 * mean)) return { ...base, angle: 0, period: 0 };
  const sameAfter = (turn: number) => {
    const [tc, ts] = [Math.cos(turn), Math.sin(turn)];
    return rim.every((p) => {
      const [dx, dy] = [p.x - g.x, p.y - g.y];
      return distanceToPolygon({ x: g.x + dx * tc - dy * ts, y: g.y + dx * ts + dy * tc }, hull) < 0.05 * mean;
    });
  };
  if (sameAfter(Math.PI / 2)) return { ...base, angle: wrap(boxDeg, 90), period: 90 };
  if (sameAfter(Math.PI)) return { ...base, angle: wrap(axisDeg, 180), period: 180 };

  // Eksen boyunca üçüncü moment, uzun kuyruğun hangi yönde olduğunu söyler.
  const along = (p: Point2D) => fx(p) * Math.cos(axis) + fy(p) * Math.sin(axis);
  const skew = triangles.reduce((sum, t) => {
    const u = t.at.map(along);
    let products = 0; // üçgende u³ integrali = alan/10 · (bütün üçlü çarpımların toplamı)
    for (let j = 0; j < 3; j++) for (let k = j; k < 3; k++) for (let l = k; l < 3; l++) products += u[j] * u[k] * u[l];
    return sum + (t.area * products) / 10;
  }, 0);
  return { ...base, angle: wrap(skew / area < 0 ? axisDeg + 180 : axisDeg, 360), period: 360 };
}

/** Seçili çizgileri taşlara ayır: aynı çoklu çizginin parçaları ve uç uca değen yaylar tek taştır. */
export function collectStones(scene: THREE.Object3D, ids: string[]): Stone[] {
  const paths = collectPaths(scene);
  const families = new Map<string, string[]>();
  for (const id of ids) {
    if (!paths.has(id)) continue;
    const key = contourFamily(id);
    families.set(key, [...(families.get(key) ?? []), id]);
  }
  type Piece = { ids: string[]; ends: Point2D[] };
  const done: Piece[] = [];
  let open: Piece[] = [];
  for (const members of families.values()) {
    // Yalnız tek parçaya bağlı uçlar açıkta kalır.
    const all = members.flatMap((id) => {
      const p = paths.get(id)!.points;
      return [p[0], p[p.length - 1]];
    });
    const ends = all.filter((e, i) => !all.some((o, j) => j !== i && near(e, o)));
    (ends.length ? open : done).push({ ids: members, ends });
  }
  while (open.length) {
    let [piece, ...rest] = open;
    for (;;) {
      const mate = rest.find((r) => r.ends.some((e) => piece.ends.some((o) => near(e, o))));
      if (!mate) break;
      const all = [...piece.ends, ...mate.ends];
      piece = {
        ids: [...piece.ids, ...mate.ids],
        ends: all.filter((e, i) => !all.some((o, j) => j !== i && near(e, o))),
      };
      rest = rest.filter((r) => r !== mate);
    }
    done.push(piece);
    open = rest;
  }
  const order = new Map(ids.map((id, i) => [id, i]));
  return done
    .map((piece) => ({ ...piece, ids: piece.ids.sort((a, b) => order.get(a)! - order.get(b)!) }))
    .sort((a, b) => order.get(a.ids[0])! - order.get(b.ids[0])!)
    .map((piece) => {
      const points = piece.ids.flatMap((id) => paths.get(id)!.points);
      return { ids: piece.ids, points, shape: measureStone(points) };
    });
}

/** Çoklu çizginin tek parçasına tıklanınca bütününü seçilmiş say. */
export function wholeContours(scene: THREE.Object3D, ids: string[]): string[] {
  const picked = new Set(ids.map(contourFamily));
  return [...collectPaths(scene).keys()].filter((id) => picked.has(contourFamily(id)));
}

export function countStones(scene: THREE.Object3D | null, types: { contourIds: string[] }[]): number {
  return scene ? types.reduce((n, t) => n + collectStones(scene, t.contourIds).length, 0) : 0;
}
