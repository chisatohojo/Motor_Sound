#pragma once

#include <cstddef>
#include <cstdint>

namespace motor_sound {
struct MotorPins { unsigned step, dir, enable, slice; };
#ifdef MOTOR_SOUND_TEST_LEGACY
inline constexpr MotorPins motor_pins[] = {{0, 1, 2, 0}, {4, 5, 6, 2}};
inline constexpr char firmware_version[] = "0.2.0";
#else
inline constexpr MotorPins motor_pins[] = {
    {0, 1, 2, 0}, {4, 5, 6, 2}, {8, 9, 10, 4}, {12, 13, 14, 6}
};
inline constexpr char firmware_version[] = "0.4.0";
#endif
inline constexpr unsigned h1_ain1 = 18, h1_ain2 = 19, h1_sleep = 20;
static_assert(h1_ain2 == h1_ain1 + 1 && h1_sleep == h1_ain1 + 2);
inline constexpr unsigned channel_count = sizeof(motor_pins) / sizeof(motor_pins[0]);
constexpr bool valid_pins() {
    uint32_t gpios = 7u << h1_ain1, slices = 0;
    for (auto pins : motor_pins) {
        if (pins.step >= 16 || pins.step % 2 || pins.slice != pins.step / 2 ||
            pins.dir >= 30 || pins.enable >= 30 || (slices & (1u << pins.slice)))
            return false;
        const unsigned assigned[] = {pins.step, pins.dir, pins.enable};
        for (auto gpio : assigned) {
            if (gpios & (1u << gpio)) return false;
            gpios |= 1u << gpio;
        }
        slices |= 1u << pins.slice;
    }
    return true;
}
static_assert(channel_count >= 2 && channel_count <= 4 && valid_pins());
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
inline constexpr unsigned protocol_version = 1;
inline constexpr unsigned stream_version = 1;
inline constexpr unsigned stream_capacity = 128;
inline constexpr unsigned stream_lead_ms = 50;
inline constexpr unsigned stream_prefill_ms = 100;
inline constexpr unsigned stream_last_ms = 86400000;
inline constexpr unsigned stream_late_us = 10000;
}
