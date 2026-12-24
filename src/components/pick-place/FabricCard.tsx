'use client';

import { usePickPlace } from '@/contexts/PickPlaceContext';
import { Button } from '@/components/ui/button';

/** Kumaşın dış çizgisi ve lazerin göstereceği köşeler. */
export default function FabricCard() {
  const { fabricContourIds, setFabricContourIds, fabricRefs, setFabricRefs } = usePickPlace();
  if (!fabricContourIds.length) {
    return (
      <p className="text-sm text-muted-foreground">
        Kumaşın bir kenarına tıklayıp «Kumaş kenarı yap» deyin; çevresinin tamamı bulunur. Seçmezseniz makine lazerle
        hizalama yapmaz.
      </p>
    );
  }
  return (
    <div className="space-y-2">
      <p className="text-sm">
        {fabricRefs.length === 0
          ? 'Lazer kumaşın köşelerini kendi seçecek. Siz seçmek isterseniz çizimde bir köşeye tıklayın.'
          : fabricRefs.length === 1
            ? 'Bir köşe daha seçin: lazer en az iki köşe gösterir.'
            : `Lazer işaretlediğiniz ${fabricRefs.length} köşeyi sırayla gösterecek.`}
      </p>
      <div className="-ml-3 flex flex-wrap">
        {fabricRefs.length > 0 && (
          <Button size="sm" variant="ghost" className="text-muted-foreground" onClick={() => setFabricRefs([])}>
            Köşeleri sil
          </Button>
        )}
        <Button size="sm" variant="ghost" className="text-muted-foreground" onClick={() => setFabricContourIds([])}>
          Kumaş seçimini kaldır
        </Button>
      </div>
    </div>
  );
}
