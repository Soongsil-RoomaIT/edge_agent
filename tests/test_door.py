from edge_agent.agent import EdgeAgent
from edge_agent.config import AgentConfig
from edge_agent.devices import DOOR, MockDoorCloser, MockDoorSensor, MockSensorReader
from edge_agent.storage import LocalStore

from conftest import command


def make_agent(door: MockDoorSensor) -> EdgeAgent:
    return EdgeAgent(
        AgentConfig(),
        MockSensorReader(seed=0),
        {DOOR: MockDoorCloser(door)},
        LocalStore(":memory:"),
        door_sensor=door,
    )


def events(agent: EdgeAgent) -> list[tuple[str, str]]:
    return [(r["type"], r["detail"]) for r in agent.store.unsynced_events()]


def test_door_events_only_on_change():
    door = MockDoorSensor(is_open=False)
    agent = make_agent(door)

    agent._check_door()  # 첫 상태 보고
    agent._check_door()  # 변화 없음
    door.is_open = True
    agent._check_door()
    door.is_open = False
    agent._check_door()

    door_events = [(t, d) for t, d in events(agent) if t in ("door_opened", "door_closed")]
    assert [t for t, _ in door_events] == ["door_closed", "door_opened", "door_closed"]
    assert '"initial": true' in door_events[0][1]
    assert '"initial": false' in door_events[1][1]


def test_remote_close_command_closes_door():
    door = MockDoorSensor(is_open=True)
    agent = make_agent(door)

    agent._handle_command(command("door-1", "CLOSE"))

    assert door.is_open is False


def test_remote_open_command_is_ignored_by_closer():
    door = MockDoorSensor(is_open=False)
    agent = make_agent(door)

    agent._handle_command(command("door-1", "OPEN"))

    assert door.is_open is False


def detail_of(agent: EdgeAgent, type_: str) -> list[dict]:
    import json

    return [json.loads(d) for t, d in events(agent) if t == type_]


def test_opening_door_schedules_auto_close_and_closing_cancels(monkeypatch):
    import time

    from edge_agent import protocol

    now = 1_765_000_000.0
    monkeypatch.setattr(time, "time", lambda: now)
    door = MockDoorSensor(is_open=False)
    agent = make_agent(door)
    agent._check_door()
    door.is_open = True
    agent._check_door()

    expected = protocol.iso(now + agent.cfg.door_auto_close_seconds)
    assert agent.cfg.door_auto_close_seconds == 600.0
    assert detail_of(agent, "door_auto_close_scheduled") == [{"autoCloseAt": expected}]
    assert agent._device_states()["door-1"] == "OPEN"

    door.is_open = False
    agent._check_door()
    assert detail_of(agent, "door_auto_close_scheduled")[-1] == {"autoCloseAt": None}
    assert agent._door_close_at is None


def test_door_due_event_once_after_timer_and_door_stays_open(monkeypatch):
    import time

    clock = [1_765_000_000.0]
    monkeypatch.setattr(time, "time", lambda: clock[0])
    door = MockDoorSensor(is_open=True)
    agent = make_agent(door)
    agent.cfg.door_auto_close_seconds = 30.0
    agent._check_door()

    clock[0] += 29
    agent._check_door_timer()
    assert detail_of(agent, "door_auto_close_due") == []

    clock[0] += 2
    agent._check_door_timer()
    agent._check_door_timer()
    assert len(detail_of(agent, "door_auto_close_due")) == 1
    assert door.is_open is True  # 닫는 서보는 향후: 문을 움직이지 않는다


def test_door_device_payload_carries_auto_close_at(monkeypatch):
    import time

    from conftest import make_agent as make_online_agent

    from edge_agent import protocol

    now = 1_765_000_000.0
    monkeypatch.setattr(time, "time", lambda: now)
    door = MockDoorSensor(is_open=True)
    agent = make_online_agent({DOOR: MockDoorCloser(door)}, door_sensor=door, online=True)
    agent._check_door()

    door_payload = [p for p in agent.mqtt.on(agent.mqtt.topic_devices) if p["id"] == "door-1"][-1]
    assert door_payload["autoCloseAt"] == protocol.iso(now + 600.0)
    scheduled = [p for p in agent.mqtt.on(agent.mqtt.topic_events) if p["type"] == "door_auto_close_scheduled"]
    assert scheduled[-1]["detail"] == {"autoCloseAt": protocol.iso(now + 600.0)}
    assert scheduled[-1]["occurredAt"] == now
