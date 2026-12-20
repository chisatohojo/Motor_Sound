#include "control.hpp"

namespace motor_sound {
Vcm::Vcm(VcmDriver& driver, unsigned seed, bool watchdog)
    : driver_(driver), key_(seed % 999999999 + 1), reason_(watchdog ? "WATCHDOG" : "BOOT") {
    driver_.sleep_bridge();
    // Include a reboot in the lockout policy, even after loss of RAM.
    rest_until_ = driver_.now_us() + rest_ms * 1000;
}

void Vcm::invalidate() {
    key_ = key_ == 999999999 ? 1 : key_ + 1;
}

unsigned Vcm::remaining_ms() const {
    const auto now = driver_.now_us();
    return now < rest_until_ ? static_cast<unsigned>((rest_until_ - now + 999) / 1000) : 0;
}

const char* Vcm::state_name() const {
    constexpr const char* states[] = {"idle", "armed", "waking", "pulse", "burst"};
    return states[static_cast<unsigned>(state_)];
}

Error Vcm::arm(unsigned key) {
    if (key != key_) return Error::session;
    if (active() || remaining_ms()) return Error::busy;
    invalidate();
    state_ = State::armed;
    reason_ = "NONE";
    return Error::none;
}

Error Vcm::pulse(unsigned key, unsigned reverse, unsigned ms) {
    if (key != key_ || state_ != State::armed) return Error::session;
    if (reverse > 1 || ms < 1 || ms > max_ms) return Error::range;
    plan_ = {};
    reverse_ = reverse;
    width_ = ms;
    wake();
    return Error::none;
}

Error Vcm::tone(unsigned key, unsigned hz, unsigned duty, unsigned cycles) {
    if (key != key_ || state_ != State::armed) return Error::session;
    if (hz < 250 || hz > 1000 || duty < 10 || duty > 50 || cycles < 1 || cycles > 8)
        return Error::range;
    const Burst candidate{hz, duty, cycles, (1000000u + hz / 2) / hz};
    if (cycles * 1000000u > 20000u * hz || candidate.duration_us() > 20000 || candidate.on_us() > 5000)
        return Error::range;
    plan_ = candidate;
    wake();
    return Error::none;
}

void Vcm::wake() {
    invalidate();
    state_ = State::waking;
    driver_.wake_bridge();
    ready_at_ = driver_.now_us() + wake_us;
}

void Vcm::stop(const char* reason) {
    driver_.sleep_bridge();
    if (state_ == State::pulse || state_ == State::burst)
        rest_until_ = driver_.now_us() + rest_ms * 1000;
    invalidate();
    state_ = State::idle;
    reason_ = reason;
}

void Vcm::tick(bool ready) {
    const auto now = driver_.now_us();
    if (state_ == State::waking) {
        if (now > ready_at_ + 10000) {
            stop("LATE");
        } else if (ready && now >= ready_at_) {
            state_ = plan_.cycles ? State::burst : State::pulse;
            if (plan_.cycles) driver_.burst(plan_);
            else driver_.one_shot(reverse_, width_ * 1000);
            deadline_ = driver_.now_us() + (plan_.cycles ? plan_.duration_us() : width_ * 1000) + 20;
        }
    } else if (state_ == State::pulse || state_ == State::burst) {
        if (driver_.pulse_finished()) stop("COMPLETE");
        else if (now >= deadline_) stop("OUTPUT");
    }
}
}
