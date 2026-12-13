#include "protocol.hpp"

#include <cstdio>

namespace motor_sound {
namespace {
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
    if (error == Error::none) error = control.execute(command);
    if (error != Error::none) {
        control.record(error);
        return std::snprintf(buffer, capacity, "ERR %s\n", error_name(error));
    }
    switch (command.op) {
    case Op::ping:
        return std::snprintf(buffer, capacity, "OK PONG Motor_Sound %u\n", protocol_version);
    case Op::version:
        return std::snprintf(buffer, capacity, "OK VERSION %s %u %u %u\n", firmware_version,
                             protocol_version, heartbeat_ms, timeout_ms);
    case Op::status:
        return status(control, buffer, capacity);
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
