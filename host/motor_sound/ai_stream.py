"""Continuous playback of confirmed AI notes over the FW 0.3.0 ring."""

from time import monotonic

from .device import DeviceError
from .player import BufferStatus


class AiOutput:
    def __init__(self, device, source, profiles, caps, *, clock=monotonic):
        if source.armed_at is None or source.timeline.base is None:
            raise DeviceError("AI バッファを先に準備してください。")
        self.device, self.source, self.clock, self.caps = device, source, clock, caps
        self.channels = {p.id for p in profiles}
        self.base = source.timeline.base
        self.due = source.armed_at + source.delay
        self.id = None
        self.started = self.sealed = False
        self.next_poll = 0.0
        self.advanced = 0
        self.status = BufferStatus(0, "filling", 0, 0, caps.capacity)
        self.initial_error = device.status().last_error
        for profile in profiles:
            device.direction(profile.id, profile.direction)

    def update(self):
        if self.source.error:
            raise DeviceError(self.source.error)
        if self.source.cancelled.is_set() or self.source.closed.is_set():
            raise DeviceError("AI 音声取得が終了しました。")
        now = self.clock()
        horizon, events = self.source.timeline.pending()
        confirmed = min(self.caps.max_time_ms, max(0, horizon - self.base))
        if not self.started and now > self.due + .35:
            raise DeviceError("AI の確定音符が設定遅延に間に合いません。")
        if self.id is None:
            if now < self.due - .40 or confirmed < self.caps.prefill_ms:
                self.source.output = ("充填中", 0, confirmed)
                return
            try:
                self.id = int(self.device.command("BEGIN"))
            except ValueError as exc:
                raise DeviceError("AI 演奏セッション識別子が不正です。") from exc
            if not 1 <= self.id <= 999999999:
                raise DeviceError("AI 演奏セッション識別子が不正です。")
        device = self.device
        device.heartbeat_if_due()
        if now >= self.next_poll:
            self._poll(now)
        if self.status.state == "done":
            raise DeviceError("AI 演奏がファームウェアのセッション上限に達しました。")

        target = min(confirmed, self.status.position + 750)
        free = self.status.free
        sent = 0
        for entry in events[:8]:
            at = entry.at - self.base
            if not free or at >= target:
                break
            if self.source.error or self.source.cancelled.is_set():
                raise DeviceError(self.source.error or "AI 演奏を停止しました。")
            if entry.channel not in self.channels:
                raise DeviceError("AI 音符のモーターが無効です。")
            if at < self.advanced:
                raise DeviceError("確定済み区間に古い音符が到着しました。")
            duration = min(entry.duration, self.caps.max_note_ms, self.caps.max_time_ms - at)
            device.command(f"ADD {self.id} {at} {entry.channel} {entry.mhz} {duration}")
            free -= 1
            sent += 1
        self.source.timeline.sent(sent)
        self.status = BufferStatus(self.status.id, self.status.state, self.status.position,
                                   self.status.horizon, free)
        next_at = events[sent].at - self.base if sent < len(events) else confirmed
        boundary = min(target, next_at)
        if boundary > self.advanced:
            if boundary == self.caps.max_time_ms:
                device.command(f"END {self.id} {boundary}")
                self.sealed = True
            else:
                device.command(f"ADV {self.id} {boundary}")
            self.advanced = boundary
        if (not self.started and self.advanced >= self.caps.prefill_ms and
                self.clock() >= self.due - self.caps.lead_ms / 1000):
            device.command(f"START {self.id}")
            self.started = True
        if self.started and self.status.state == "running" and self.advanced <= self.status.position:
            raise DeviceError("確定音符の先行バッファが尽きました。")
        self.source.output = (self.status.state if self.started else "充填中",
                              self.status.position, max(0, self.advanced - self.status.position))

    def _poll(self, now):
        try:
            sid, state, pos, horizon, free = self.device.command("BSTAT").split()
            status = BufferStatus(int(sid), state, int(pos), int(horizon), int(free))
        except ValueError as exc:
            raise DeviceError("AI 演奏の BSTAT 応答が不正です。") from exc
        if (status.id != self.id or status.state not in ("filling", "armed", "running", "done")
                or not 0 <= status.position <= status.horizon <= self.advanced
                or not 0 <= status.free <= self.caps.capacity):
            actual = self.device.status()
            raise DeviceError(f"AI 演奏バッファ停止 ({actual.last_stop} / {actual.last_error})。")
        self.status, self.next_poll = status, now + .06
