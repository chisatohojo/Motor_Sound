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
    constexpr const char* states[] = {"idle", "armed", "waking", "pulse"};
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
    invalidate();
    reverse_ = reverse;
    width_ = ms;
    state_ = State::waking;
    driver_.wake_bridge();
    ready_at_ = driver_.now_us() + wake_us;
    return Error::none;
}

void Vcm::stop(const char* reason) {
    driver_.sleep_bridge();
    if (state_ == State::pulse) rest_until_ = driver_.now_us() + rest_ms * 1000;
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
            state_ = State::pulse;
            driver_.one_shot(reverse_, width_ * 1000);
            deadline_ = driver_.now_us() + width_ * 1000 + 20;
        }
    } else if (state_ == State::pulse) {
        if (driver_.pulse_finished()) stop("COMPLETE");
        else if (now >= deadline_) stop("OUTPUT");
    }
}
}
