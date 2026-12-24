from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_CONFIG_DIR = Path(__file__).resolve().parent
_RUNTIME_ROOT = _CONFIG_DIR.parents[1]  # io-cam-runtime/
_REPO_ROOT = _RUNTIME_ROOT.parent
_DEFAULT_MOTION = _CONFIG_DIR / "motion.json"


def _dotenv_files() -> tuple[str, ...] | None:
    """Tek `.env` — repo kökü. Tüm app (frontend + runtime) buradan okur.

    Eskiden ``io-cam-runtime/.env`` de okunuyordu; iki dosyanın değerleri
    çakışınca kafa karıştırıyordu. Artık yalnızca kök ``.env`` kullanılır.
    """
    path = _REPO_ROOT / ".env"
    return (str(path),) if path.is_file() else None


def _load_motion_defaults() -> dict:
    if _DEFAULT_MOTION.is_file():
        return json.loads(_DEFAULT_MOTION.read_text(encoding="utf-8"))
    return {}


_motion = _load_motion_defaults()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="IO_CAM_",
        env_file=_dotenv_files(),
        env_file_encoding="utf-8",
        # .env değişince process env'de eski değer kalmasın diye file'ı her seferinde oku
        env_ignore_empty=True,
        extra="ignore",
    )

    host: str = "0.0.0.0"
    port: int = 8000
    cors_origins: str = "http://localhost:9002,http://127.0.0.1:9002"

    calibration_dir: Path = Field(
        default_factory=lambda: Path(__file__).resolve().parents[2] / "calibration"
    )

    mock_hardware: bool = False
    serial_port: str = "/dev/ttyUSB0"
    serial_baud: int = 115200
    # GcodeDriver.send() komut başına deadline (s); kart 'ok' göndermezse burada
    # MarlinError fırlatır. Hareket + dwell + rotation için yeterli olmalı (≥ 5 s).
    serial_timeout_s: float = 10.0

    settling_ms: int = 300
    empty_stone_retries: int = 5
    vacuum_pick_retries: int = 2
    vacuum_sensor_pin: int | None = None
    # Sensörü OKUYAN komut ({pin} yerine pin gelir). Marlin: M43 (PINS_DEBUGGING ister);
    # Klipper: ``QUERY_BUTTON BUTTON=vacuum``.
    vacuum_sensor_query: str = "M43 P{pin}"
    vacuum_sensor_inverted: bool = False
    # stop() eldeki taşı bitirmesi için döngüye bu kadar süre tanır, sonra keser.
    stop_timeout_s: float = Field(default=20.0, gt=0)
    # Taşı "düz" saymak için en düşük detektör güveni.
    pick_min_confidence: float = Field(default=0.50, ge=0.0, le=1.0)
    # Taşın ölçülen boyu çizimdekinden en çok bu oranda ayrılabilir (0,3 = %30). 0 = bakma.
    pick_size_tolerance: float = Field(default=0.30, ge=0.0, le=2.0)

    min_contour_area: int = 50
    blur_kernel: int = 3
    match_threshold: float = 0.25

    glue_cell_size_mm: float = 20.0
    glue_cols: int = 100
    glue_rows: int = 100

    camera_index: int = 0
    camera_idle_fps: float = 24.0
    # Kameradan istenen çözünürlük. Değişirse kamera konumu yeniden hesaplanmalı.
    camera_width: int = Field(default=1920, ge=320, le=7680)
    camera_height: int = Field(default=1080, ge=240, le=4320)
    fast_detect_threshold: int = 130
    max_contour_area: int = 80000
    show_mask: bool = False
    invert_threshold: bool = True

    camera_jpeg_quality: int = 60
    # Stream optimize: encode öncesi downscale (0 = devre dışı).
    # 720p/1080p kamera → 640px'e düşür base64 payload'u küçült + encode hızlansın.
    camera_stream_max_width: int = 640

    # VLM detection — .env'den canlı okunur (load_settings); frontend kodu değişmez.
    vlm_prompt: str = "single black rhinestone"
    # Tek VLM çağrısında tarama limiti — saçaktaki true taşlardan biri seçilir.
    vlm_max_stones: int = Field(default=10, ge=1, le=100)
    # Pick: her VLM çağrısı 1 taş (hızlı). False ise o kutu maskelenir ve
    # sıradaki tek taş aranır. Bu kadar false taştan sonra yeni kareye geçilir.
    vlm_false_skip_limit: int = Field(default=6, ge=1, le=30)
    # HuggingFace model id — 0.6B: tiiuae/Falcon-Perception, 0.3B: tiiuae/Falcon-Perception-300M
    vlm_model: str = "tiiuae/Falcon-Perception"
    # False (varsayılan): Falcon açılışta değil, ilk tespit isteğinde yüklenir/derlenir.
    # True: açılışta arka planda yükle (eski davranış; ilk kare hazır olur, açılış meşgul).
    falcon_preload: bool = False

    # Taş bulucu: "yolo" (üretim; Falcon yüklenmez) | "falcon" (yalnızca etiketleme).
    # Değişince runtime yeniden başlatılmalı.
    detector: Literal["falcon", "yolo"] = "yolo"
    # Boşsa datasets/detector_model/best.pt («Yeni taş» ekranı üretir).
    yolo_weights: str = ""
    yolo_conf: float = Field(default=0.25, ge=0.01, le=0.95)
    yolo_imgsz: int = Field(default=1024, ge=320, le=2048)

    # Orientation CNN (ONNX) — VLM bbox crop → true / false
    orientation_model_dir: Path = Field(
        default_factory=lambda: _RUNTIME_ROOT / "datasets" / "orientation_model_v2"
    )

    rotation_axis: Literal["A", "E"] = _motion.get("rotation_axis", "A")  # type: ignore[arg-type]
    safe_z: float = _motion.get("safe_z", 5.0)
    pick_z: float = _motion.get("pick_z", 0.5)
    glue_z: float = _motion.get("glue_z", 0.5)
    place_z: float = _motion.get("place_z", 0.5)
    xy_feed: float = _motion.get("xy_feed", 3000)
    z_feed: float = _motion.get("z_feed", 600)
    rotation_feed: float = _motion.get("rotation_feed", 3600)
    vacuum_on_dwell_s: float = _motion.get("vacuum_on_dwell_s", 0.15)
    vacuum_off_dwell_s: float = _motion.get("vacuum_off_dwell_s", 0.15)
    glue_dwell_s: float = _motion.get("glue_dwell_s", 0.5)

    # ── Klipper + MG90S Z servosu + yapıştırıcı şırıngası (firmware=klipper) ──
    # Yükseklikler tabla üstünden mm. Değerler CAD modelinden; kurulumda ölçüp düzeltin.
    firmware: Literal["marlin", "klipper"] = "marlin"
    kl_velocity: float = Field(default=700.0, gt=0, le=1000)  # mm/s
    kl_accel: float = Field(default=6500.0, gt=0, le=12000)  # mm/s²
    kl_rot_velocity: float = Field(default=900.0, gt=0)  # °/s
    kl_rot_accel: float = Field(default=12000.0, gt=0)
    kl_servo_top_deg: float = 28.0  # kafa en üstteyken servo açısı
    kl_servo_dir: Literal[1, -1] = 1
    kl_servo_deg_s: float = Field(default=460.0, gt=0)  # yük altında 60° ≈ 0,13 s
    kl_servo_lag_s: float = Field(default=0.04, ge=0)
    kl_settle_s: float = Field(default=0.05, ge=0)
    kl_vacuum_on_s: float = Field(default=0.08, ge=0)
    kl_vacuum_off_s: float = Field(default=0.08, ge=0)
    kl_blow_s: float = Field(default=0.03, ge=0, le=0.5)  # bırakırken üfleme; 0 = kapalı
    kl_vacuum_sensor: bool = False  # [gcode_button vakum] bağlıysa
    # Tepsi vurucusu (solenoid): her alıştan sonra kafa damla bırakırken bir kez vurur
    # (süreye eklenmez). Düz taş kalmazsa art arda ``kl_tap_long`` kez vurur. 0 = kapalı.
    kl_tap_long: int = Field(default=5, ge=0, le=10)
    kl_tap_on_s: float = Field(default=0.1, gt=0, le=0.2)  # bobin ısınmasın
    kl_tap_off_s: float = Field(default=0.15, ge=0.1)
    # Hazne oluğu: tepside bundan az taş görünürse titrer. 0 = hazne yok, elle besleme.
    kl_feed_below: int = Field(default=15, ge=0, le=60)
    kl_feed_long_s: float = Field(default=1.0, ge=0.1, le=5)  # tepsi boşken
    kl_tray_settle_s: float = Field(default=0.25, ge=0)  # taşların durulması
    # Oluğun ağzı tepsinin sol ön köşesinde: nozul x < … ve y < … bölgesinden taş almaz.
    kl_chute_x: float = 72.0
    kl_chute_y: float = -698.0  # daha önde şırınga iğnesi oluğa değer
    kl_tray: tuple[float, float, float, float] = (7.0, 127.0, -722.0, -578.0)  # iç alan x1 x2 y1 y2
    kl_tray_z: float = 10.5
    # Taşın merkezi tepsi duvarına en çok bu kadar yaklaşabilir: vantuz yarıçapı + pay.
    kl_pick_margin: float = Field(default=3.5, ge=0, le=20)
    kl_camera_z: float = Field(default=223.0, gt=0)  # tepsi kamerasının merceği, tabladan mm
    kl_tray_wall_z: float = 20.0
    kl_fabric_z: float = 16.0  # levha 15 mm + kumaş 1 mm
    kl_press_mm: float = Field(default=0.8, ge=0, le=2)  # vantuz esnemesi; motor mili sınırı 2 mm
    kl_obstacle_z: float = 20.0  # tepsi–kumaş yolundaki en yüksek nokta (tepsi kenarı)
    kl_clearance: float = Field(default=0.7, gt=0)
    # Yapıştırıcı şırıngası: iğne ucu, inikken nozulun ``dx`` sağında ve ``dy`` önündedir.
    # Şırınga değişince uygulamadaki "Yapıştırıcı" sekmesinden ölçülür (dispenser.json).
    kl_needle_dx: float = Field(default=0.0, ge=-5, le=5)
    kl_needle_dy: float = Field(default=12.0, ge=7, le=17)
    kl_needle_gap: float = Field(default=0.4, ge=0.1, le=2)  # iğne ucu ile kumaş arası
    kl_needle_top_deg: float = 28.0  # iğne en yukarıdayken servo açısı
    kl_needle_dir: Literal[1, -1] = 1
    kl_dot_s: float = Field(default=0.12, ge=0.02, le=2)  # hava valfi açık: damlanın büyüklüğü
    kl_dot_tail_s: float = Field(default=0.06, ge=0, le=1)  # basınç boşalsın, iplik kopsun
    kl_syringe_dots: int = Field(default=500, ge=1)  # bir şırıngadan çıkan damla; tartarak düzelt
    # Deneme kartı: işe başlarken ve uzun beklemeden sonra uçtaki kurumuş yapıştırıcı buraya atılır.
    kl_purge_x: float = 222.0
    kl_purge_y: float = -620.0
    kl_purge_z: float = 15.6
    kl_purge_dots: int = Field(default=3, ge=0, le=20)
    kl_purge_idle_s: float = Field(default=20.0, gt=0)
    kl_low_zone_y: float = -540.0
    kl_camera_clear_y: float = -540.0
    # Kumaş hizalama: kafadaki artı lazer, ortası nozulun ``dx`` sağına, ``dy`` arkasına iner.
    kl_laser_dx: float = Field(default=-10.0, ge=-16, le=-4)
    kl_laser_dy: float = Field(default=-13.0, ge=-19, le=-7)
    # Onay butonu ([gcode_button onay]): kısa basış sıradaki nokta, uzun basış başlat.
    kl_confirm_button: bool = True
    kl_confirm_hold_s: float = Field(default=1.0, ge=0.5, le=5)
    kl_camera_latency_s: float = Field(default=0.10, ge=0)

    # P3-G45: WebSocket auth token — ``?token=`` query param ile doğrulama.
    # Boş string → auth disabled (dev/test). Production'ta ``IO_CAM_CONTROL_TOKEN``
    # env var ile set et.
    control_token: str = ""

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()


def load_settings() -> Settings:
    """``.env`` dosyasını her çağrıda yeniden okur — prompt değişince runtime restart gerekmez."""
    return Settings()
