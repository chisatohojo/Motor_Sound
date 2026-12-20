#pragma once

#include <cstdint>

namespace motor_sound {
enum class Error;

// Simulation only. No GPIO writer or USB command can run this schedule.
struct VcmWaveform {
    static constexpr unsigned carrier_us = 50, coast_us = 50;
    unsigned half_us, cycles, duty;

    // Each sweep/scale step uses a whole number of balanced periods.
    static VcmWaveform tone(unsigned millihz, unsigned cycles, unsigned duty) {
        if (millihz < 10000 || millihz > 1000000 || duty < 1 || duty > 100) return {};
        return {(500000000u + millihz / 2) / millihz, cycles, duty};
    }

    int sample(uint64_t elapsed_us) const {
        if (half_us <= coast_us || elapsed_us >= 2ull * cycles * half_us) return 0;
        const auto phase = elapsed_us % half_us;
        if (phase >= half_us - coast_us || phase % carrier_us * 100 >= duty * carrier_us) return 0;
        return elapsed_us / half_us % 2 ? -1 : 1;
    }
};

// Two PIO ticks per us. Only complete 100-tick carrier slots are driven.
struct Burst {
    unsigned hz{}, duty{}, cycles{}, half_ticks{};
    unsigned carriers() const { return half_ticks / 100 - 1; }
    unsigned duration_us() const { return half_ticks * cycles; }
    unsigned on_us() const { return carriers() * duty * cycles; }
    unsigned half_count_minus_one() const { return 2 * cycles - 1; }
    uint32_t word(unsigned slot) const {
        // JMP decrement executes N+1 times. Include setup, OUT and branch cycles.
        const unsigned gap = half_ticks - 100 * carriers();
        const unsigned pins = slot & 1 ? 5 : 6;
        return (carriers() - 1) | ((duty - 2) << 6) | (pins << 12)
               | ((92 - duty) << 15) | ((gap - 7) << 22);
    }
};

// The output backend must enforce pulse length independently of USB and tick().
class VcmDriver {
public:
    virtual uint64_t now_us() const = 0;
    virtual void sleep_bridge() {}
    virtual void wake_bridge() {}
    virtual void one_shot(bool, unsigned) {}
    virtual void burst(const Burst&) {}
    virtual bool pulse_finished() const { return true; }
};

class Vcm {
public:
    static constexpr unsigned wake_us = 2000, max_ms = 5, rest_ms = 1000;
    static constexpr uint32_t shot_word(bool reverse, unsigned width_us) {
        return ((reverse ? 6u : 5u) << 29) | (2 * width_us - 2);
    }
    enum class State { idle, armed, waking, pulse, burst };
    Vcm(VcmDriver& driver, unsigned seed, bool watchdog);
    Error arm(unsigned key);
    Error pulse(unsigned key, unsigned reverse, unsigned ms);
    Error tone(unsigned key, unsigned hz, unsigned duty, unsigned cycles);
    const Burst& plan() const { return plan_; }
    void stop(const char* reason);
    void tick(bool ready);
    bool active() const { return state_ != State::idle; }
    unsigned key() const { return key_; }
    unsigned remaining_ms() const;
    const char* state_name() const;
    const char* reason() const { return reason_; }
    unsigned width() const { return width_; }
    unsigned direction() const { return reverse_; }

private:
    void wake();
    Burst plan_{};
    void invalidate();
    VcmDriver& driver_;
    unsigned key_, width_{1};
    bool reverse_{};
    State state_{State::idle};
    const char* reason_;
    uint64_t ready_at_{}, deadline_{}, rest_until_{};
};
}
