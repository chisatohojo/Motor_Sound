#pragma once

#include <cstddef>
#include <cstdint>

namespace motor_sound {
inline constexpr unsigned channel_count = 2;
inline constexpr double min_hz = 50;
inline constexpr double max_hz = 1000;
inline constexpr unsigned min_duration_ms = 1;
inline constexpr unsigned max_duration_ms = 5000;
inline constexpr unsigned heartbeat_ms = 250;
inline constexpr unsigned timeout_ms = 1000;
inline constexpr unsigned watchdog_ms = 250;
inline constexpr unsigned settle_us = 20000;
inline constexpr unsigned edge_guard_us = 2;
inline constexpr std::size_t max_line = 96;
inline constexpr char firmware_version[] = "0.2.0";
inline constexpr unsigned protocol_version = 1;
inline constexpr unsigned stream_version = 1;
inline constexpr unsigned stream_capacity = 128;
inline constexpr unsigned stream_lead_ms = 50;
inline constexpr unsigned stream_prefill_ms = 100;
inline constexpr unsigned stream_last_ms = 86400000;
inline constexpr unsigned stream_late_us = 10000;
}
