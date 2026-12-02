"""설정 로딩. config/config.toml (없으면 기본값) 을 읽는다."""

from __future__ import annotations

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.9~3.10 (Raspberry Pi OS bullseye)
    import tomli as tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path


@dataclass
class MqttConfig:
    host: str = "localhost"
    port: int = 1883
    username: str | None = None
    password: str | None = None
    tls: bool = False
    # 브로커가 자체 서명 인증서를 쓸 때 그 CA 인증서(ca.crt) 경로. 없으면 시스템 기본 CA 로 검증한다.
    # 상대 경로는 설정 파일이 있는 폴더 기준.
    ca_file: str | None = None
    # 브로커 단절 감지 속도에 직접 영향. paho 는 약 1.5 x keepalive 안에 끊김을 감지한다.
    keepalive: int = 4
    topic_prefix: str = "roomcare"


@dataclass
class Thresholds:
    co2_high: float = 1000.0  # ppm
    pm25_high: float = 35.0  # ug/m3, 초과 시 환경부 '나쁨'
    pm10_high: float = 80.0  # ug/m3, 초과 시 환경부 '나쁨'
    humidity_high: float = 70.0  # %, 초과하면 제습기 켜기 (제습기 없으면 환기)
    humidity_off: float = 60.0  # %, 이하로 내려가야 제습기 끄기 (켜기/끄기 사이는 현재 상태 유지)
    temperature_high: float = 30.0  # C


# 클라우드 config 메시지의 키 (camelCase) -> Thresholds 필드
THRESHOLD_KEYS = {
    "co2High": "co2_high",
    "pm25High": "pm25_high",
    "pm10High": "pm10_high",
    "humidityHigh": "humidity_high",
    "humidityOff": "humidity_off",
    "temperatureHigh": "temperature_high",
    # cloud-server / 프론트 자동제어 설정 이름 (settings) 도 그대로 받는다
    "co2Open": "co2_high",
    "pm25On": "pm25_high",
    "humidityOn": "humidity_high",
}

# 원격으로 바꿀 수 있는 기준값의 안전 범위. 잘못된 값(예: CO2 5000)으로
# 자동제어가 사실상 꺼지거나 창문이 계속 열리는 것을 막는다.
SAFE_RANGES = {
    "co2_high": (600.0, 2000.0),
    "pm25_high": (15.0, 75.0),
    "pm10_high": (30.0, 150.0),
    "humidity_high": (40.0, 85.0),
    "humidity_off": (30.0, 80.0),
    "temperature_high": (24.0, 35.0),
}


def apply_threshold_update(current: Thresholds, update: object) -> Thresholds:
    """클라우드에서 받은 기준값 변경을 검증해서 새 Thresholds 를 돌려준다.

    일부 키만 보내도 된다. 하나라도 잘못되면 ValueError (전체 거부).
    """
    if not isinstance(update, dict) or not update:
        raise ValueError("thresholds must be a non-empty object")
    changes: dict[str, float] = {}
    for key, value in update.items():
        name = THRESHOLD_KEYS.get(key)
        if name is None:
            raise ValueError(f"unknown threshold: {key}")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{key} must be a number")
        low, high = SAFE_RANGES[name]
        if not low <= value <= high:
            raise ValueError(f"{key}={value} outside safe range {low:g}..{high:g}")
        changes[name] = float(value)
    result = replace(current, **changes)
    if result.humidity_off >= result.humidity_high:
        raise ValueError(
            f"humidityOff ({result.humidity_off:g}) must be below humidityHigh ({result.humidity_high:g})"
        )
    return result


@dataclass
class HardwareConfig:
    """use_mock_devices = false 일 때 hardware 레포 HardwareBundle 에 넘기는 값.

    액추에이터는 기본으로 모두 꺼져 있다. 배선과 기구 동작을 직접 확인한 것만 켠다.
    """

    temperature_model: str = "SHT31"  # SHT31 | DHT11 | DHT22
    # true = DHT 온습도 센서만 사용 (CO2·미세먼지 센서 없음, 그 값은 null 로 전송).
    # false 면 SCD41(CO2) 과 PMS7003(미세먼지) 도 연결되어 있어야 시작된다.
    dht_only: bool = False
    window_motor: bool = False
    # 버튼 서보 구성: 서보 하나(GPIO18)가 창문/공기청정기/제습기 버튼을 모두 누르고,
    # 누르는 동안 기기별 LED 가 켜진다. window_motor 와 같이 쓸 수 없다.
    button_panel: bool = False
    window_button: bool = False  # 버튼으로 여닫는 창문 (button_panel 필요)
    window_initial: str = "unknown"  # open | closed | unknown. unknown 이면 누르지 않음
    purifier: bool = False
    # 버튼 서보 가전은 상태를 모르면 누르지 않는다. 실제 전원을 보고 "on" / "off" 로 적는다.
    purifier_initial: str = "unknown"  # on | off | unknown
    dehumidifier: bool = False
    dehumidifier_initial: str = "unknown"
    door_sensor: bool = False
    door_verified: bool = False  # 문 센서 설치 및 동작 확인 완료
    door_closer: bool = False  # door_sensor + door_verified 필요
    door_magnetic: bool = False  # GPIO23 에 연결한 자석식 접점 센서
    window_touch: bool = False  # 공용 버튼 창문의 실제 상태를 GPIO24에서 확인
    touch_verified: bool = False  # 창문 닫힘 중 HIGH가 유지되는지 확인 완료
    gas_sensor: bool = False
    gas_active_low: bool = True
    gas_warmup_seconds: float = 180.0

    def bundle_kwargs(self) -> dict:
        def initial(name: str, value: str) -> bool | None:
            mapping = {"on": True, "off": False, "unknown": None}
            if value not in mapping:
                raise ValueError(f"hardware.{name} must be on, off or unknown (got {value!r})")
            return mapping[value]

        if self.temperature_model not in ("SHT31", "DHT11", "DHT22"):
            raise ValueError(f"hardware.temperature_model: {self.temperature_model!r}")
        if self.dht_only and self.temperature_model == "SHT31":
            raise ValueError("hardware.dht_only = true 는 temperature_model 이 DHT11 / DHT22 여야 함")
        if self.button_panel and self.window_motor:
            raise ValueError("hardware.button_panel 과 window_motor 는 같이 쓸 수 없음 (GPIO17/27/22 겹침)")
        if self.window_button and not self.button_panel:
            raise ValueError("hardware.window_button = true 는 button_panel = true 가 필요함")
        if self.door_magnetic and not self.door_sensor:
            raise ValueError("hardware.door_magnetic = true requires door_sensor = true")
        if self.window_touch and not (self.window_button and self.touch_verified):
            raise ValueError(
                "hardware.window_touch = true requires window_button = true and touch_verified = true"
            )
        window_states = {"open": True, "closed": False, "unknown": None}
        if self.window_initial not in window_states:
            raise ValueError(
                f"hardware.window_initial must be open, closed or unknown (got {self.window_initial!r})"
            )
        kwargs = {
            "starter": self.dht_only,
            "temperature_model": self.temperature_model,
            "window_motor": self.window_motor,
            "purifier": self.purifier,
            "purifier_initial": initial("purifier_initial", self.purifier_initial),
            "dehumidifier": self.dehumidifier,
            "dehumidifier_initial": initial("dehumidifier_initial", self.dehumidifier_initial),
            "door_sensor": self.door_sensor,
            "door_verified": self.door_verified,
            "door_closer": self.door_closer,
        }
        if self.door_magnetic:
            # 기본 설정에서는 예전 HardwareBundle에 모르는 인자를 넘기지 않는다.
            kwargs["door_magnetic"] = True
        if self.window_touch:
            kwargs.update(window_touch=True, touch_verified=True)
        if self.gas_sensor:
            kwargs.update(
                gas_sensor=True,
                gas_active_low=self.gas_active_low,
                gas_warmup_seconds=self.gas_warmup_seconds,
            )
        if self.button_panel:
            # 버튼 서보 구성을 모르는 예전 hardware 레포에서도 기존 설정은 그대로 돌게, 켰을 때만 넘긴다
            kwargs.update(
                button_panel=True,
                window_button=self.window_button,
                window_initial=window_states[self.window_initial],
            )
        return kwargs


@dataclass
class AgentConfig:
    device_id: str = "room-001"
    sample_interval: float = 2.0  # 센서 측정 주기(초). NFR: 5초 이내 전달
    # 끊김 감지 후 오프라인 모드로 넘어가기까지의 유예 시간(초).
    # 감지 시간(~1.5 x keepalive = 6s) + 유예(2s) + 측정 주기(2s) <= 10s 가 되도록 잡는다. (NFR03)
    offline_grace: float = 2.0
    db_path: str = "data/edge.db"
    retention_days: int = 7
    # status heartbeat 주기(초). 클라우드는 10초 동안 아무 메시지가 없으면 오프라인으로 본다.
    status_interval: float = 3.0
    # 클라우드 서버 heartbeat(cloud-status) 가 이 시간(초) 동안 안 오면 오프라인 모드로 전환.
    # 브로커는 살아 있고 클라우드 서버만 죽은 경우를 잡는다. 0 = 사용 안 함 (클라우드가 아직 안 보냄)
    # 켤 때는 timeout + offline_grace + 0.5 <= 10 이 되게 (예: 5)
    cloud_heartbeat_timeout: float = 0.0
    # 현관문이 이 시간(초) 동안 계속 열려 있으면 자동 닫기 예정 시각에 도달한 것으로 본다 (SAD ADR-010).
    # 엣지만 시간을 센다. 실제로 닫는 서보는 미장착이라 예정 시각 보고와 경과 이벤트까지만 한다. 시연용 30.0
    door_auto_close_seconds: float = 600.0
    use_mock_devices: bool = True
    mqtt: MqttConfig = field(default_factory=MqttConfig)
    thresholds: Thresholds = field(default_factory=Thresholds)
    hardware: HardwareConfig = field(default_factory=HardwareConfig)


def load_config(path: str | Path = "config/config.toml") -> AgentConfig:
    path = Path(path)
    if not path.exists():
        return AgentConfig()

    with path.open("rb") as f:
        raw = tomllib.load(f)

    mqtt = MqttConfig(**raw.pop("mqtt", {}))
    if mqtt.ca_file:
        if not mqtt.tls:
            raise ValueError("[mqtt] ca_file 은 tls = true 일 때만 쓸 수 있음")
        ca = Path(mqtt.ca_file).expanduser()
        if not ca.is_absolute():
            ca = path.parent / ca
        if not ca.is_file():
            raise FileNotFoundError(f"[mqtt] ca_file 이 없음: {ca}")
        mqtt.ca_file = str(ca.resolve())
    thresholds = Thresholds(**raw.pop("thresholds", {}))
    hardware = HardwareConfig(**raw.pop("hardware", {}))
    return AgentConfig(**raw, mqtt=mqtt, thresholds=thresholds, hardware=hardware)
