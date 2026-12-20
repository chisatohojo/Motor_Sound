#include "protocol.hpp"

#include <algorithm>
#include <cinttypes>
#include <cstdio>

namespace motor_sound {
namespace {
int diagnostic(const Controller& control, char* line, std::size_t capacity) {
    const auto& fault = control.first_fault();
    const auto& t = control.timing;
    const auto state = control.stream_status();
    int used = std::snprintf(line, capacity,
        "OK DIAG {\"boot\":\"%s\",\"boot_id\":%u,\"sid\":%u,\"state\":\"%s\",\"fault\":",
        stop_name(control.boot_reason), control.boot_id, state.id, stream_name(state.state));
    if (used < 0 || static_cast<std::size_t>(used) >= capacity) return -1;
    int extra;
    if (fault) {
        constexpr const char* kinds[] = {"HORIZON", "LATE", "EVENT", "REJECTED", "TIMEOUT", "USB_LOST"};
        extra = std::snprintf(line + used, capacity - used,
            "{\"sid\":%u,\"cause\":\"%s\",\"error\":\"%s\",\"time_us\":%" PRIu64
            ",\"position_ms\":%u,\"horizon_ms\":%u,\"queued\":%u,\"next_ms\":%d,\"late_us\":%" PRIu64
            ",\"heartbeat_age_us\":%" PRIu64 "}", fault->id, kinds[static_cast<unsigned>(fault->kind)],
            error_name(fault->error), fault->time_us, fault->position_ms, fault->horizon_ms, fault->queued,
            fault->has_next ? static_cast<int>(fault->next_ms) : -1, fault->late_us, fault->heartbeat_age_us);
    } else {
        extra = std::snprintf(line + used, capacity - used, "null");
    }
    if (extra < 0 || static_cast<std::size_t>(extra) >= capacity - used) return -1;
    used += extra;
    extra = std::snprintf(line + used, capacity - used,
        ",\"tick_us\":%" PRIu64 ",\"ready_us\":%" PRIu64 ",\"add_us\":%" PRIu64
        ",\"pwm_us\":%" PRIu64 ",\"status_us\":%" PRIu64 ",\"start_late_us\":%" PRIu64
        ",\"rx_peak\":%u,\"tx_peak\":%u,\"tx_stalls\":%u,\"cache_hits\":%u,\"cache_misses\":%u}\n",
        t.tick_us, t.ready_us, t.add_us, t.pwm_us, t.status_us, t.start_late_us,
        t.rx_peak, t.tx_peak, t.tx_stalls, t.cache_hits, t.cache_misses);
    return extra < 0 || static_cast<std::size_t>(extra) >= capacity - used ? -1 : used + extra;
}

int status(const Controller& control, char* line, std::size_t capacity) {
    int used = std::snprintf(line, capacity,
        "OK STATUS {\"clock_hz\":%lu,\"last_stop\":\"%s\",\"last_error\":\"%s\",\"channels\":[",
        static_cast<unsigned long>(control.clock_hz), stop_name(control.last_stop),
        error_name(control.error));
    for (unsigned i = 0; i < channel_count; ++i) {
        if (used < 0 || static_cast<std::size_t>(used) >= capacity) return -1;
        const auto& channel = control.channels[i];
        const auto& pwm = channel.pwm;
        const int added = std::snprintf(line + used, capacity - used,
            "%s{\"channel\":%u,\"state\":\"%s\",\"direction\":%u,\"duration_ms\":%u,"
            "\"requested_hz\":%.9f,\"actual_hz\":%.9f,\"error_hz\":%.9f,\"div16\":%u,\"top\":%u}",
            i ? "," : "", i + 1, state_name(channel.state), static_cast<unsigned>(channel.direction),
            channel.duration_ms, pwm.requested, pwm.actual, pwm.actual - pwm.requested, pwm.div16, pwm.top);
        if (added < 0 || static_cast<std::size_t>(added) >= capacity - used) return -1;
        used += added;
    }
    const auto tail = std::snprintf(line + used, capacity - used, "]}\n");
    return tail < 0 || static_cast<std::size_t>(tail) >= capacity - used ? -1 : used + tail;
}
}

int handle_line(Controller& control, LineReader::Result line, char* buffer, std::size_t capacity) {
    Command command;
    auto error = line.error;
    if (error == Error::none) error = parse(line.line, command);
    if (error == Error::none) {
        if (command.op == Op::add) {
            const auto began = control.now_us();
            error = control.execute(command);
            control.timing.add_us = std::max(control.timing.add_us, control.now_us() - began);
        } else {
            error = control.execute(command);
        }
    }
    if (error != Error::none) {
        control.record(error);
        return std::snprintf(buffer, capacity, "ERR %s\n", error_name(error));
    }
    switch (command.op) {
    case Op::vcaps:
        return std::snprintf(buffer, capacity, "OK VCAPS 2 H1 PULSE %u %u %u TONE 250 1000 10 50 8 20000 5000\n",
                             Vcm::max_ms, Vcm::rest_ms, Vcm::wake_us);
    case Op::vstatus: {
        const auto& v = control.h1;
        const auto& b = v.plan();
        return std::snprintf(buffer, capacity, "OK VSTATUS %u %s %u %u %u %s %u %u %u %u\n",
                             v.key(), v.state_name(), v.direction(), v.width(), v.remaining_ms(), v.reason(),
                             b.hz, b.duty, b.cycles, b.half_ticks);
    }
    case Op::varm: return std::snprintf(buffer, capacity, "OK VARM %u\n", control.h1.key());
    case Op::vpulse: return std::snprintf(buffer, capacity, "OK VPULSE\n");
    case Op::vstop: return std::snprintf(buffer, capacity, "OK VSTOP\n");
    case Op::vdisarm: return std::snprintf(buffer, capacity, "OK VDISARM\n");
    case Op::vtone: return std::snprintf(buffer, capacity, "OK VTONE\n");
    case Op::ping:
        return std::snprintf(buffer, capacity, "OK PONG Motor_Sound %u\n", protocol_version);
    case Op::version:
        return std::snprintf(buffer, capacity, "OK VERSION %s %u %u %u\n", firmware_version,
                             protocol_version, heartbeat_ms, timeout_ms);
    case Op::status: {
        const auto began = control.now_us();
        const auto length = status(control, buffer, capacity);
        control.timing.status_us = std::max(control.timing.status_us, control.now_us() - began);
        return length;
    }
    case Op::diag: return diagnostic(control, buffer, capacity);
    case Op::caps:
        return std::snprintf(buffer, capacity, "OK CAPS %u %u %u %u %u %u %u %u %u\n",
                             stream_version, channel_count, stream_capacity,
                             static_cast<unsigned>(min_hz * 1000), static_cast<unsigned>(max_hz * 1000),
                             max_duration_ms, stream_lead_ms, stream_prefill_ms, stream_last_ms);
    case Op::bstat: {
        const auto info = control.stream_status();
        return std::snprintf(buffer, capacity, "OK BSTAT %u %s %u %u %u\n", info.id,
                             stream_name(info.state), info.position_ms, info.horizon_ms, info.free);
    }
    case Op::begin: return std::snprintf(buffer, capacity, "OK BEGIN %u\n", control.stream_status().id);
    case Op::heartbeat: return std::snprintf(buffer, capacity, "OK HEARTBEAT\n");
    case Op::note: return std::snprintf(buffer, capacity, "OK NOTE\n");
    case Op::freq: return std::snprintf(buffer, capacity, "OK FREQ\n");
    case Op::sync: return std::snprintf(buffer, capacity, "OK SYNC\n");
    case Op::dir: return std::snprintf(buffer, capacity, "OK DIR\n");
    case Op::stop: return std::snprintf(buffer, capacity, "OK STOP\n");
    case Op::add: return std::snprintf(buffer, capacity, "OK ADD\n");
    case Op::advance: return std::snprintf(buffer, capacity, "OK ADV\n");
    case Op::end: return std::snprintf(buffer, capacity, "OK END\n");
    case Op::start: return std::snprintf(buffer, capacity, "OK START\n");
    case Op::clear: return std::snprintf(buffer, capacity, "OK CLEAR\n");
    }
    return -1;
}
}
