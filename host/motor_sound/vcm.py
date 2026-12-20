"""H1 diagnostics protocol. A session belongs to one worker connection."""

from dataclasses import dataclass
from time import monotonic

from .device import DeviceError, Rejected


@dataclass(frozen=True)
class Burst:
    hz: int = 440
    duty: int = 20
    cycles: int = 2

    def __post_init__(self):
        if (not all(type(n) is int for n in (self.hz, self.duty, self.cycles))
                or not 250 <= self.hz <= 1000 or not 10 <= self.duty <= 50 or not 1 <= self.cycles <= 8):
            raise ValueError("250～1000 Hz・10～50%・1～8 周期の整数")
        if self.cycles * 1000000 > self.hz * 20000 or self.duration_us > 20000:
            raise ValueError("発音時間が 20 ms を超えます")
        if self.on_us > 5000:
            raise ValueError("合計通電時間が 5 ms を超えます")

    @property
    def half_ticks(self):
        return (1000000 + self.hz // 2) // self.hz

    @property
    def carriers(self):
        return self.half_ticks // 100 - 1

    @property
    def duration_us(self):
        return self.half_ticks * self.cycles

    @property
    def on_us(self):
        return self.carriers * self.duty * self.cycles

    @property
    def frequency(self):
        return 1000000 / self.half_ticks


@dataclass(frozen=True)
class BridgeStatus:
    key: int
    state: str
    reverse: int
    width: int
    cooldown: int
    reason: str
    tone_capable: bool = False
    burst: Burst | None = None

    @classmethod
    def parse(cls, reply, tone_capable=False):
        try:
            key, state, direction, width, cooldown, reason, *extra = reply.split()
            burst = None
            if tone_capable:
                hz, duty, cycles, half = map(int, extra)
                if any((hz, duty, cycles, half)):
                    burst = Burst(hz, duty, cycles)
                    if half != burst.half_ticks:
                        raise ValueError
            elif extra:
                raise ValueError
            result = cls(int(key), state, int(direction), int(width), int(cooldown), reason, tone_capable, burst)
            if (state not in ("idle", "armed", "waking", "pulse", "burst") or not 1 <= result.key <= 999999999
                    or (state == "burst" and not burst) or (state == "pulse" and burst)
                    or direction not in ("0", "1") or not 1 <= result.width <= 5
                    or not 0 <= result.cooldown <= 1000):
                raise ValueError
            return result
        except ValueError as exc:
            raise DeviceError("H1 の状態応答が不正です") from exc


class BridgeSession:
    def __init__(self, device, emit, log):
        self.device, self.emit, self.log = device, emit, log
        self.identity = object()
        self.status = None
        self.tone_capable = False
        self.next_poll = 0.

    @property
    def active(self):
        return self.status is not None and self.status.state != "idle"

    def request(self, command):
        reply = self.device.command(command)
        self.log(f"H1   {command} → OK {reply}".rstrip())
        return reply

    def probe(self):
        version = self.device.version.firmware
        if version in ("0.2.0", "0.3.0", "0.3.1"):
            return False
        try:
            caps = self.request("VCAPS")
            self.tone_capable = (version != "0.4.0" and
                                 caps == "2 H1 PULSE 5 1000 2000 TONE 250 1000 10 50 8 20000 5000")
            if not self.tone_capable and caps != "1 H1 PULSE 5 1000 2000":
                return False
        except Rejected:
            return False
        self.refresh(publish=False)
        if self.active:
            self.request("VDISARM")
            self.refresh(publish=False)
        return True

    def refresh(self, *, publish=True):
        reply = self.device.command("VSTATUS")
        status = BridgeStatus.parse(reply, self.tone_capable)
        if status != self.status:
            if self.status is None or status.state != self.status.state or status.reason != self.status.reason:
                self.log(f"H1   VSTATUS → {reply}")
            self.status = status
            if publish:
                self.emit("h1", (self.identity, status))
        self.next_poll = monotonic() + (.02 if status.state in ("waking", "pulse", "burst") else .12)

    def service(self):
        if self.active:
            self.device.heartbeat_if_due()
        if (self.active or self.status.cooldown) and monotonic() >= self.next_poll:
            self.refresh()

    def operate(self, action, identity, *values):
        if identity is not self.identity:
            raise DeviceError("H1 の接続が変わりました。再度有効化してください")
        if action == "h1_arm":
            self.refresh(publish=False)
            if self.active or self.status.cooldown:
                raise DeviceError("H1 は駆動中または休止中です")
            key = int(self.request(f"VARM {self.status.key}"))
            self.refresh()
            if self.status.state != "armed" or key != self.status.key:
                raise DeviceError("H1 の有効化を確認できません")
        elif action == "h1_pulse":
            key, reverse, width = values
            if (self.status.state != "armed" or self.status.key != key or type(key) is not int
                    or type(reverse) is not int or reverse not in (0, 1)
                    or type(width) is not int or not 1 <= width <= 5):
                raise DeviceError("H1 単発指令が無効です")
            self.request(f"VPULSE {key} {reverse} {width}")
            self.refresh()
        elif action == "h1_tone":
            key, hz, duty, cycles = values
            if (not self.tone_capable or self.status.state != "armed"
                    or type(key) is not int or key != self.status.key):
                raise DeviceError("H1 バーストに未対応または許可が失効しました")
            plan = Burst(hz, duty, cycles)
            self.request(f"VTONE {key} {plan.hz} {plan.duty} {plan.cycles}")
            self.refresh()
            if self.status.burst != plan:
                raise DeviceError("H1 バースト設定の応答が一致しません")
        elif action in ("h1_stop", "h1_disarm"):
            self.request("VSTOP" if action == "h1_stop" else "VDISARM")
            self.refresh()
        else:
            raise DeviceError("未対応の H1 操作です")
