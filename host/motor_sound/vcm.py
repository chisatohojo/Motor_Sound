"""H1 diagnostics protocol. A session belongs to one worker connection."""

from dataclasses import dataclass
from time import monotonic

from .device import DeviceError, Rejected


@dataclass(frozen=True)
class BridgeStatus:
    key: int
    state: str
    reverse: int
    width: int
    cooldown: int
    reason: str

    @classmethod
    def parse(cls, reply):
        try:
            key, state, direction, width, cooldown, reason = reply.split()
            result = cls(int(key), state, int(direction), int(width), int(cooldown), reason)
            if (state not in ("idle", "armed", "waking", "pulse") or not 1 <= result.key <= 999999999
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
        self.next_poll = 0.

    @property
    def active(self):
        return self.status is not None and self.status.state != "idle"

    def request(self, command):
        reply = self.device.command(command)
        self.log(f"H1   {command} → OK {reply}".rstrip())
        return reply

    def probe(self):
        if self.device.version.firmware != "0.4.0":
            return False
        try:
            if self.request("VCAPS") != "1 H1 PULSE 5 1000 2000":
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
        status = BridgeStatus.parse(reply)
        if status != self.status:
            if self.status is None or status.state != self.status.state or status.reason != self.status.reason:
                self.log(f"H1   VSTATUS → {reply}")
            self.status = status
            if publish:
                self.emit("h1", (self.identity, status))
        self.next_poll = monotonic() + (.02 if status.state in ("waking", "pulse") else .12)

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
        elif action in ("h1_stop", "h1_disarm"):
            self.request("VSTOP" if action == "h1_stop" else "VDISARM")
            self.refresh()
        else:
            raise DeviceError("未対応の H1 操作です")
