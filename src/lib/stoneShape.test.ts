import assert from 'node:assert/strict';
import { test } from 'node:test';
import * as THREE from 'three';
import type { Point2D } from '@/Utils/contourAngle';
import { collectStones, measureStone, wholeContours } from '@/lib/stoneShape';

const turn = (pts: Point2D[], deg: number, dx = 0, dy = 0) => {
  const [c, s] = [Math.cos((deg * Math.PI) / 180), Math.sin((deg * Math.PI) / 180)];
  return pts.map((p) => ({ x: p.x * c - p.y * s + dx, y: p.x * s + p.y * c + dy }));
};
const ring = (f: (a: number) => Point2D) => Array.from({ length: 80 }, (_, i) => f((2 * Math.PI * i) / 80));
const navette = ring((a) => ({ x: 5 * Math.cos(a), y: 2.5 * Math.sin(a) }));
const square = [{ x: -3, y: -3 }, { x: 3, y: -3 }, { x: 3, y: 3 }, { x: -3, y: 3 }];
// Damla: yuvarlak gövde solda, sivri uç sağda
const drop = [{ x: 7, y: 0 }, ...Array.from({ length: 41 }, (_, i) => {
  const a = ((65 + (230 * i) / 40) * Math.PI) / 180;
  return { x: 3 * Math.cos(a), y: 3 * Math.sin(a) };
})];

const line = (id: string, pts: Point2D[]) => {
  const o = new THREE.Object3D();
  o.userData = { type: 'SPLINE', handle: id, data: { points: pts } };
  return o;
};
const scene = (...o: THREE.Object3D[]) => new THREE.Group().add(...o);

test('şekillerin simetrisi, açısı ve boyu', () => {
  assert.equal(measureStone(ring((a) => ({ x: 4 * Math.cos(a), y: 4 * Math.sin(a) }))).period, 0);
  for (const a of [0, 20, 95, 170]) {
    const n = measureStone(turn(navette, a, 30, -8));
    assert.equal(n.period, 180);
    assert.ok(Math.abs(n.angle - a) < 1.5, `navet ${a} → ${n.angle}`);
    assert.ok(Math.abs(n.length - 10) < 0.1 && Math.abs(n.width - 5) < 0.1);
    assert.ok(Math.hypot(n.x - 30, n.y + 8) < 0.05);
  }
  const sq = measureStone(turn(square, 30));
  assert.equal(sq.period, 90);
  assert.ok(Math.abs(sq.angle - 30) < 0.1);
});

test('damlanın ucu hangi yöndeyse açı o yöndür', () => {
  const at0 = measureStone(drop);
  for (const a of [0, 60, 135, 200, 315]) {
    const d = measureStone(turn(drop, a));
    assert.equal(d.period, 360);
    assert.ok(Math.abs(((d.angle - a + 540) % 360) - 180) < 1.5, `damla ${a} → ${d.angle}`);
    // Ortası taşla birlikte döner; kutu ortası gibi kaymaz.
    const [e] = turn([at0], a);
    assert.ok(Math.hypot(d.x - e.x, d.y - e.y) < 0.05);
  }
});

test('parçalı çoklu çizgi tek taştır', () => {
  const half = navette.length / 2;
  const a = line('A1_seg_0', navette.slice(0, half + 1));
  const b = line('A1_seg_1', [...navette.slice(half), navette[0]]);
  const s = scene(a, b);
  const stones = collectStones(s, ['A1_seg_0', 'A1_seg_1']);
  assert.equal(stones.length, 1);
  assert.equal(stones[0].shape.period, 180);
  assert.ok(Math.hypot(stones[0].shape.x, stones[0].shape.y) < 0.05);
  assert.deepEqual(wholeContours(s, ['A1_seg_1']).sort(), ['A1_seg_0', 'A1_seg_1']);
});

test('iki ayrı yay birleşir, köşesi değen kapalı taşlar birleşmez', () => {
  const half = navette.length / 2;
  const arcs = scene(line('7', navette.slice(0, half + 1)), line('8', [...navette.slice(half), navette[0]]));
  assert.equal(collectStones(arcs, ['7', '8']).length, 1);
  const closed = (id: string, dx: number) => line(id, turn([...square, square[0]], 0, dx, 0));
  assert.equal(collectStones(scene(closed('1', 0), closed('2', 6)), ['1', '2']).length, 2);
});
