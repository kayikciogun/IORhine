import type * as THREE from 'three';
import type { Point2D } from '@/Utils/contourAngle';
import { extractLineGeometryPoints, extractPointsFromSceneObject } from '@/lib/contourPlacement';
import { getDefaultRuntimeClientConfig } from '@/lib/runtimeClient';

/** Uçları bundan yakın çizgiler birleşik sayılır (mm). */
export const JOIN_MM = 0.1;
const TYPES = new Set(['LINE', 'ARC', 'CIRCLE', 'LWPOLYLINE', 'POLYLINE', 'SPLINE', 'ELLIPSE']);

type Path = { id: string; points: Point2D[] };
export type FabricContour = { ids: string[]; points: Point2D[] };

const near = (a: Point2D, b: Point2D) => Math.hypot(a.x - b.x, a.y - b.y) <= JOIN_MM;
/** Çoklu çizginin parçaları ``<handle>_seg_<n>`` adını taşır. */
export const contourFamily = (id: string) => id.replace(/_seg_\d+$/, '');

export function contourIdOf(obj: THREE.Object3D): string {
  return (obj.userData?.handle as string | undefined) || obj.uuid;
}

export function collectPaths(scene: THREE.Object3D): Map<string, Path> {
  const out = new Map<string, Path>();
  scene.traverse((obj) => {
    if (!TYPES.has(obj.userData?.type)) return;
    const drawn = extractLineGeometryPoints(obj as Parameters<typeof extractLineGeometryPoints>[0]);
    const points = drawn.length > 1 ? drawn : extractPointsFromSceneObject(obj);
    if (points.length > 1) out.set(contourIdOf(obj), { id: contourIdOf(obj), points });
  });
  return out;
}

/**
 * Seçilen çizgi(ler)den başlayıp uç uca eklenenleri izleyerek kapalı kumaş çizgisini bulur.
 * Tek bir kenara tıklamak yeter. Yol çatallanırsa seçim genişletilsin diye hata verir.
 */
export function followFabricContour(scene: THREE.Object3D, seeds: string[]): FabricContour {
  const paths = collectPaths(scene);
  const wanted = new Set(seeds.filter((id) => paths.has(id)));
  const first = paths.get([...wanted][0] ?? '');
  if (!first) throw new Error('Kumaşın dış çizgisinden bir kenar seçin');

  const used = new Set([first.id]);
  const points = [...first.points];
  const isClosed = () => points.length > 2 && near(points[0], points[points.length - 1]);
  while (!isClosed()) {
    const head = points[points.length - 1];
    const next = [...paths.values()].filter(
      (p) => !used.has(p.id) && (near(p.points[0], head) || near(p.points[p.points.length - 1], head)),
    );
    const picks = [
      next.filter((p) => wanted.has(p.id)),
      next.filter((p) => contourFamily(p.id) === contourFamily(first.id)),
      next,
    ].find((c) => c.length > 0);
    if (!picks) throw new Error('Çizgi kapanmıyor: kumaşın dış çizgisinde boşluk var');
    if (picks.length > 1) {
      throw new Error('Çizgi çatallanıyor: kumaşın dış kenarlarını tek tek seçip yeniden deneyin');
    }
    const p = picks[0];
    used.add(p.id);
    const seq = near(p.points[0], head) ? p.points : [...p.points].reverse();
    points.push(...seq.slice(1));
  }
  const missed = [...wanted].filter((id) => !used.has(id));
  if (missed.length) throw new Error('Seçilen kenarlar tek bir kapalı çizgi oluşturmuyor');
  points.pop();
  return { ids: [...used], points };
}

/** Seçilen köşe/uç noktaları, tıklanma sırasıyla. Aralarında çizgi varsa ya da nokta yoksa boş. */
export function pickedPoints(objects: Iterable<unknown>): Point2D[] {
  const out: Point2D[] = [];
  for (const o of objects) {
    const data = (o as THREE.Object3D).userData?.data as { isVertexPoint?: boolean; point?: Point2D } | undefined;
    if (!data?.isVertexPoint || !data.point) return [];
    out.push({ x: data.point.x, y: data.point.y });
  }
  return out;
}

/** Kumaş çizgisini ve referansları makineye gönder; boş liste önceki kumaşı siler. */
export async function sendFabricContour(points: Point2D[], refs: Point2D[]): Promise<void> {
  const { restBaseUrl } = getDefaultRuntimeClientConfig();
  const res = await fetch(`${restBaseUrl}/api/fabric/contour`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ points: points.map((p) => [p.x, p.y]), refs: refs.map((p) => [p.x, p.y]) }),
  });
  if (!res.ok) {
    const { detail } = (await res.json().catch(() => ({}))) as { detail?: unknown };
    throw new Error(typeof detail === 'string' ? detail : `Kumaş çizgisi gönderilemedi (${res.status})`);
  }
}
