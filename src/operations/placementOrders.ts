import type * as THREE from 'three';
import type { PickPlaceConfig, StoneType, PlacementOrder } from '@/types/pickplace';
import { collectStones } from '@/lib/stoneShape';

/** DXF sahnesinden yerleştirme satırları üretir (CSV export için). */
export function buildPlacementOrders(
  scene: THREE.Scene | THREE.Group,
  stoneTypes: StoneType[],
  cfg: PickPlaceConfig,
): PlacementOrder[] {
  const orders: PlacementOrder[] = [];
  let index = 0;
  const pitch = cfg.cellSize;

  for (const st of stoneTypes) {
    for (const { ids, shape } of collectStones(scene, st.contourIds)) {

      const col = index % cfg.rowLength;
      const row = Math.floor(index / cfg.rowLength);
      const pickX = cfg.stripOriginX + col * pitch + cfg.cellSize / 2;
      const pickY = cfg.stripOriginY + row * pitch + cfg.cellSize / 2;

      orders.push({
        index,
        stoneTypeId: st.id,
        stoneTypeName: st.name || st.id,
        shapeId: ids[0],
        pickX,
        pickY,
        placeX: shape.x,
        placeY: shape.y,
        placeAngle: shape.angle,
        thickness: st.thickness ?? 2,
        length: shape.length,
        width: shape.width,
        period: shape.period,
      });
      index++;
    }
  }

  return orders;
}
