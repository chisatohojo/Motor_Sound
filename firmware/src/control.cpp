#include "control.hpp"

#include <algorithm>
#include <cmath>

namespace motor_sound {
namespace {
bool integer(std::string_view token, unsigned& value) {
    value = 0;
    if (token.empty() || token.size() > 9) return false;
    for (char ch : token) {
        if (ch < '0' || ch > '9') return false;
        value = value * 10 + static_cast<unsigned>(ch - '0');
    }
    return true;
}

bool decimal(std::string_view token, double& value) {
    value = 0;
    double place = 0;
    bool has_digit = false;
    for (char ch : token) {
        if (ch == '.' && place == 0) {
            place = 1;
            continue;
        }
        if (ch < '0' || ch > '9') return false;
        has_digit = true;
        if (place == 0) {
            value = value * 10 + (ch - '0');
        } else {
            place *= 0.1;
            value += (ch - '0') * place;
        }
    }
    return has_digit;
}
}

double midi_hz(unsigned note) {
    return 440.0 * std::exp2((static_cast<double>(note) - 69.0) / 12.0);
}

std::optional<Pwm> plan_pwm(uint32_t clock_hz, double hz) {
    if (!std::isfinite(hz) || hz < min_hz || hz > max_hz || !clock_hz) return {};
    const double cycles16 = static_cast<double>(clock_hz) * 16;
    const double target = cycles16 / hz;
    const auto whole_target = static_cast<unsigned>(target);
    const bool exact_target = target == whole_target;
    const unsigned ceil_target = whole_target + !exact_target;
    const auto guard = (static_cast<uint64_t>(clock_hz) * edge_guard_us + 999999) / 1000000;
    struct Candidate { unsigned div{}, counts{}, product{}; };
    Candidate below{}, above{};
    // Keep integer divider settings when they yield the same error; they have no divider jitter.
    for (unsigned phase = 0; phase < 2; ++phase) {
        for (unsigned div = phase ? 17 : 16; div <= 4095; div += phase ? 1 : 16) {
            if (phase && div % 16 == 0) continue;
            if (ceil_target > 65537u * div || whole_target < 2u * div) continue;
            const auto floor_counts = whole_target / div;
            for (unsigned counts = floor_counts; counts <= floor_counts + 1; ++counts) {
                if (counts > 65536) continue;
                if ((counts / 2) * (div / 16) < guard) continue;
                const unsigned product = div * counts;
                if (exact_target && product == whole_target)
                    return Pwm{div, counts - 1, counts / 2, hz, cycles16 / product};
                if (product <= whole_target && product > below.product) below = {div, counts, product};
                if (product > whole_target && (!above.product || product < above.product))
                    above = {div, counts, product};
            }
        }
    }
    if (!below.product && !above.product) return {};
    const double below_error = below.product ? std::abs(cycles16 / below.product - hz) : INFINITY;
    const double above_error = above.product ? std::abs(cycles16 / above.product - hz) : INFINITY;
    const auto order = [](Candidate c) { return (c.div % 16 ? 4096u : 0u) + c.div; };
    const auto best = below_error < above_error ||
        (below_error == above_error && order(below) <= order(above)) ? below : above;
    return Pwm{best.div, best.counts - 1, best.counts / 2, hz, cycles16 / best.product};
}

const char* error_name(Error error) {
    constexpr const char* names[] = {"NONE", "COMMAND", "SYNTAX", "CHANNEL", "RANGE", "LINE",
                                     "PWM", "TX_OVERFLOW", "SESSION", "BUSY", "ORDER",
                                     "BUFFER_FULL", "UNDERRUN"};
    return names[static_cast<unsigned>(error)];
}

const char* stop_name(Stop reason) {
    constexpr const char* names[] = {"BOOT", "WATCHDOG", "COMPLETE", "STOP", "TIMEOUT",
                                     "USB_LOST", "DIR", "BUFFER"};
    return names[static_cast<unsigned>(reason)];
}

const char* state_name(State state) {
    constexpr const char* names[] = {"idle", "pending", "playing"};
    return names[static_cast<unsigned>(state)];
}

Error parse(std::string_view line, Command& command) {
    std::array<std::string_view, 6> tokens;
    unsigned count = 0;
    while (true) {
        const auto start = line.find_first_not_of(" \t");
        if (start == line.npos) break;
        if (count == tokens.size()) return Error::syntax;
        line.remove_prefix(start);
        const auto end = line.find_first_of(" \t");
        tokens[count++] = line.substr(0, end);
        if (end == line.npos) break;
        line.remove_prefix(end);
    }
    if (!count) return Error::syntax;

    struct Definition { std::string_view name; Op op; unsigned count; };
    constexpr Definition commands[] = {
        {"PING", Op::ping, 1}, {"VERSION", Op::version, 1}, {"STATUS", Op::status, 1},
        {"HEARTBEAT", Op::heartbeat, 1}, {"NOTE", Op::note, 4}, {"FREQ", Op::freq, 4},
        {"SYNC", Op::sync, 4}, {"DIR", Op::dir, 3}, {"STOP", Op::stop, 1},
        {"CAPS", Op::caps, 1}, {"BEGIN", Op::begin, 1}, {"ADD", Op::add, 6},
        {"ADV", Op::advance, 3}, {"END", Op::end, 3}, {"BSTAT", Op::bstat, 1},
        {"START", Op::start, 2}, {"CLEAR", Op::clear, 2}, {"DIAG", Op::diag, 1},
#ifndef MOTOR_SOUND_TEST_LEGACY
        {"VCAPS", Op::vcaps, 1}, {"VSTATUS", Op::vstatus, 1}, {"VARM", Op::varm, 2},
        {"VDISARM", Op::vdisarm, 1}, {"VPULSE", Op::vpulse, 4}, {"VSTOP", Op::vstop, 1},
        {"VTONE", Op::vtone, 5},
#endif
    };
    command = {};
    for (const auto& def : commands) {
        if (def.name != tokens[0]) continue;
#ifdef MOTOR_SOUND_TEST_LEGACY
        if (def.op == Op::diag) return Error::command;
#endif
        if (count != def.count) return Error::syntax;
        command.op = def.op;
        if (count == 1) return Error::none;
        if (def.op >= Op::caps) {
            for (unsigned i = 1; i < count; ++i)
                if (!integer(tokens[i], command.args[i - 1])) return Error::syntax;
            return Error::none;
        }
        unsigned channel = 1;
        if (def.op != Op::sync) {
            if (!integer(tokens[1], channel)) return Error::syntax;
            if (channel < 1 || channel > channel_count) return Error::channel;
        }
        const unsigned index = channel - 1;
        command.mask = def.op == Op::sync ? 0b0011u : 1u << index;
        if (def.op == Op::dir) {
            if (tokens[2] != "0" && tokens[2] != "1") return Error::range;
            command.direction = tokens[2] == "1";
            return Error::none;
        }
        if (!integer(tokens[3], command.duration[index])) return Error::syntax;
        const auto duration = command.duration[index];
        if (duration < min_duration_ms || duration > max_duration_ms) return Error::range;
        if (def.op == Op::note) {
            unsigned note;
            if (!integer(tokens[2], note)) return Error::syntax;
            if (note > 127) return Error::range;
            command.hz[index] = midi_hz(note);
        } else if (def.op == Op::sync) {
            if (!decimal(tokens[1], command.hz[0]) || !decimal(tokens[2], command.hz[1]))
                return Error::syntax;
            command.duration[1] = duration;
        } else if (!decimal(tokens[2], command.hz[index])) {
            return Error::syntax;
        }
        for (unsigned i = 0; i < channel_count; ++i) {
            if ((command.mask & (1u << i)) && (command.hz[i] < min_hz || command.hz[i] > max_hz))
                return Error::range;
        }
        return Error::none;
    }
    return Error::command;
}

LineReader::Result LineReader::push(char byte) {
    if (byte == '\n') {
        const Result result{true, overflow_ ? Error::line : invalid_ ? Error::syntax : Error::none,
                            {data_.data(), size_}};
        reset();
        return result;
    }
    if (cr_) invalid_ = true;
    if (byte == '\r') {
        cr_ = true;
    } else if (size_ == max_line) {
        overflow_ = true;
    } else {
        if ((byte < ' ' && byte != '\t') || byte > '~') invalid_ = true;
        data_[size_++] = byte;
    }
    return {};
}

void LineReader::reset() {
    size_ = 0;
    cr_ = invalid_ = overflow_ = false;
}

bool LineReader::pending_stop() const {
    if (invalid_ || overflow_) return false;
    auto whitespace = [](char c) { return c == ' ' || c == '\t'; };
    std::size_t offset = 0;
    while (offset < size_ && whitespace(data_[offset])) ++offset;
    if (offset == size_) return false;
    constexpr char stop[] = "STOP";
    for (std::size_t i = 0; offset < size_; ++offset, ++i) {
        if (i < sizeof(stop) - 1 ? data_[offset] != stop[i] : !whitespace(data_[offset]))
            return false;
    }
    return true;
}

Controller::Controller(MotorDriver& driver, uint32_t clock, bool watchdog_reset, unsigned session_seed)
    : boot_reason(watchdog_reset ? Stop::watchdog : Stop::boot), boot_id(session_seed),
      last_stop(boot_reason), clock_hz(clock), h1(driver, session_seed, watchdog_reset), driver_(driver) {
    stream_.id = session_seed % 999999999;
    driver_.stop(all_channels);
}

Mask Controller::active() const {
    Mask mask = 0;
    for (unsigned i = 0; i < channel_count; ++i)
        if (channels[i].state != State::idle) mask |= 1u << i;
    return mask;
}

void Controller::stop(Mask mask) {
    if (mask & pending_sync_) {
        mask |= pending_sync_;
        pending_sync_ = 0;
    }
    driver_.stop(mask);
    for (unsigned i = 0; i < channel_count; ++i) {
        if (mask & (1u << i)) channels[i].state = State::idle;
    }
}

Error Controller::execute(const Command& command) {
    const auto op = command.op;
    if (op == Op::vcaps || op == Op::vstatus) return Error::none;
    if (op == Op::vstop || op == Op::vdisarm) {
        h1.stop(op == Op::vstop ? "VSTOP" : "DISARM");
        return Error::none;
    }
    if (op == Op::vtone)
        return h1.tone(command.args[0], command.args[1], command.args[2], command.args[3]);
    if (op == Op::varm) {
        if (stream_.open() || active()) return Error::busy;
        const auto result = h1.arm(command.args[0]);
        if (result == Error::none) lease_ = driver_.now_us() + timeout_ms * 1000;
        return result;
    }
    if (op == Op::vpulse) return h1.pulse(command.args[0], command.args[1], command.args[2]);
    if (h1.active() && (op == Op::dir || op == Op::freq || op == Op::note || op == Op::sync ||
                        (op >= Op::begin && op <= Op::clear && op != Op::bstat))) return Error::busy;
    if (command.op >= Op::caps) return stream_command(command);
    if (command.op == Op::stop) {
        h1.stop("STOP");
        if (stream_.open()) close_stream(StreamState::stopped, Stop::stop);
        else {
            stop(all_channels);
            last_stop = Stop::stop;
        }
    } else if (command.op == Op::heartbeat) {
        last_heartbeat_ = driver_.now_us();
        lease_ = last_heartbeat_ + timeout_ms * 1000;
    } else if (command.op == Op::dir) {
        if (stream_.open()) return Error::busy;
        stop(command.mask);
        for (unsigned i = 0; i < channel_count; ++i) {
            if (!(command.mask & (1u << i))) continue;
            driver_.set_direction(i, command.direction);
            channels[i].direction = command.direction;
        }
        last_stop = Stop::direction;
    } else if (command.op == Op::freq || command.op == Op::note || command.op == Op::sync) {
        if (stream_.open()) return Error::busy;
        std::array<Pwm, channel_count> plans{};
        for (unsigned i = 0; i < channel_count; ++i) {
            if (!(command.mask & (1u << i))) continue;
            const auto plan = plan_pwm(clock_hz, command.hz[i]);
            if (!plan) return Error::pwm;
            plans[i] = *plan;
        }
        const bool had_active = active() != 0;
        stop(command.mask);
        for (unsigned i = 0; i < channel_count; ++i) {
            if (command.mask & (1u << i)) driver_.prepare(i, plans[i]);
        }
        const auto now = driver_.now_us();
        if (!had_active) lease_ = now + timeout_ms * 1000;
        for (unsigned i = 0; i < channel_count; ++i) {
            if (!(command.mask & (1u << i))) continue;
            auto& channel = channels[i];
            channel.state = State::pending;
            channel.pwm = plans[i];
            channel.duration_ms = command.duration[i];
            channel.deadline = now + settle_us;
        }
        if (command.op == Op::sync) pending_sync_ = command.mask;
    }
    return Error::none;
}

bool Controller::tick(bool start_ready) {
    const auto now = driver_.now_us();
    if (tick_seen_) timing.tick_us = std::max(timing.tick_us, now - last_tick_);
    last_tick_ = now;
    tick_seen_ = true;
    if (start_ready) {
        if (ready_seen_) timing.ready_us = std::max(timing.ready_us, now - last_ready_);
        last_ready_ = now;
        ready_seen_ = true;
    }
    if (h1.active() && now >= lease_) {
        h1.stop("TIMEOUT");
        last_stop = Stop::timeout;
        return true;
    }
    if (h1.active()) h1.tick(start_ready);
    if ((active() || stream_.open()) && now >= lease_) {
        if (stream_.open()) {
            save_fault(FaultKind::timeout, Error::none);
            close_stream(StreamState::fault, Stop::timeout);
        }
        else {
            stop(all_channels);
            last_stop = Stop::timeout;
        }
        return true;
    }
    Mask ready = 0, done = 0;
    for (unsigned i = 0; i < channel_count; ++i) {
        const auto& channel = channels[i];
        if (now < channel.deadline) continue;
        if (start_ready && channel.state == State::pending) ready |= 1u << i;
        if (channel.state == State::playing) done |= 1u << i;
    }
    if (done) {
        stop(done);
        if (!stream_.open()) last_stop = Stop::complete;
    }
    if (ready) {
        driver_.start(ready);
        pending_sync_ &= ~ready;
        const auto started = driver_.now_us();
        for (unsigned i = 0; i < channel_count; ++i) {
            if (!(ready & (1u << i))) continue;
            auto& channel = channels[i];
            channel.state = State::playing;
            channel.deadline = started + channel.duration_ms * 1000;
        }
    }
    tick_stream(now, start_ready);
    return false;
}

void Controller::disconnected() {
    h1.stop("USB_LOST");
    tick_seen_ = ready_seen_ = false;
    if (stream_.open()) {
        save_fault(FaultKind::usb, Error::none);
        close_stream(StreamState::fault, Stop::usb_lost);
    }
    else {
        stop(all_channels);
        last_stop = Stop::usb_lost;
    }
}

const char* stream_name(StreamState state) {
    constexpr const char* names[] = {"idle", "filling", "armed", "running", "done", "stopped", "fault"};
    return names[static_cast<unsigned>(state)];
}

bool Controller::Stream::open() const {
    return state == StreamState::filling || state == StreamState::armed || state == StreamState::running;
}

StreamStatus Controller::stream_status() const {
    return {stream_.id, stream_.state, stream_.position, stream_.horizon, stream_capacity - stream_.size};
}

void Controller::close_stream(StreamState state, Stop reason) {
    stop(all_channels);
    stream_.head = stream_.size = stream_.horizon = 0;
    stream_.state = state;
    last_stop = reason;
}

void Controller::save_fault(FaultKind kind, Error reason, uint64_t late_us) {
    if (fault_saved_) return;
    const auto now = driver_.now_us();
    const bool positioned = (stream_.state == StreamState::armed || stream_.state == StreamState::running)
        && now >= stream_.epoch;
    const unsigned position = positioned ? static_cast<unsigned>(std::min<uint64_t>(
        (now - stream_.epoch) / 1000, stream_last_ms)) : stream_.position;
    fault_ = FaultSnapshot{now, now - last_heartbeat_, late_us, stream_.id, position, stream_.horizon,
        stream_.size, stream_.size ? stream_.events[stream_.head].at : 0, kind, reason, stream_.size != 0};
    fault_saved_ = true;
}

Error Controller::buffer_fault(Error reason, FaultKind kind, uint64_t late_us) {
    save_fault(kind, reason, late_us);
    close_stream(StreamState::fault, Stop::buffer);
    error = reason;
    return reason;
}

std::optional<Pwm> Controller::cached_pwm(unsigned mhz) {
    for (const auto& entry : pwm_cache_) {
        if (entry.mhz && entry.mhz == mhz) {
            ++timing.cache_hits;
            return entry.pwm;
        }
    }
    ++timing.cache_misses;
    const auto began = driver_.now_us();
    const auto plan = plan_pwm(clock_hz, mhz / 1000.0);
    timing.pwm_us = std::max(timing.pwm_us, driver_.now_us() - began);
    if (plan) {
        pwm_cache_[cache_cursor_] = {mhz, *plan};
        cache_cursor_ = (cache_cursor_ + 1) % pwm_cache_.size();
    }
    return plan;
}

void Controller::record(Error value) {
    error = value;
    if (value != Error::none && h1.active()) h1.stop(error_name(value));
    if (value == Error::tx_overflow && stream_.open()) buffer_fault(value);
}

Error Controller::stream_command(const Command& command) {
    const auto& arg = command.args;
    if (command.op == Op::caps || command.op == Op::bstat || command.op == Op::diag) return Error::none;
    if (command.op == Op::begin) {
        if (stream_.open() || active()) return Error::busy;
        stream_.id = stream_.id == 999999999 ? 1 : stream_.id + 1;
        stream_.head = stream_.size = stream_.horizon = stream_.position = stream_.last_at = 0;
        stream_.last_channel = 0;
        stream_.end_by_channel.fill(0);
        stream_.sealed = false;
        stream_.state = StreamState::filling;
        fault_saved_ = false;
        timing = {};
        tick_seen_ = ready_seen_ = false;
        error = Error::none;
        last_heartbeat_ = driver_.now_us();
        lease_ = last_heartbeat_ + timeout_ms * 1000;
        return Error::none;
    }
    if (!stream_.open() || arg[0] != stream_.id) return Error::session;
    if (command.op == Op::clear) {
        close_stream(StreamState::stopped, Stop::stop);
        return Error::none;
    }
    if (command.op == Op::start) {
        if (stream_.state != StreamState::filling || (!stream_.sealed && stream_.horizon < stream_prefill_ms))
            return Error::busy;
        stream_.epoch = driver_.now_us() + stream_lead_ms * 1000;
        stream_.state = StreamState::armed;
        return Error::none;
    }
    if (stream_.sealed) return Error::order;
    if (arg[1] < stream_.horizon || arg[1] > stream_last_ms)
        return buffer_fault(Error::order);
    if (command.op == Op::add) {
        const unsigned at = arg[1], channel = arg[2], mhz = arg[3], duration = arg[4];
        if (channel < 1 || channel > channel_count) return buffer_fault(Error::channel);
        if (duration < min_duration_ms || duration > max_duration_ms || duration > stream_last_ms - at)
            return buffer_fault(Error::range);
        if (at < stream_.last_at || (at == stream_.last_at && channel <= stream_.last_channel)
                || at < stream_.end_by_channel[channel - 1])
            return buffer_fault(Error::order);
        if (stream_.size == stream_capacity) return buffer_fault(Error::buffer_full);
        const auto pwm = cached_pwm(mhz);
        if (!pwm) return buffer_fault(Error::pwm);
        const auto tail = (stream_.head + stream_.size) % stream_capacity;
        stream_.events[tail] = {at, channel, duration, *pwm};
        ++stream_.size;
        stream_.last_at = at;
        stream_.last_channel = channel;
        stream_.end_by_channel[channel - 1] = at + duration;
        return Error::none;
    }
    if (command.op == Op::end) {
        if (!arg[1]) return buffer_fault(Error::range);
        for (auto end : stream_.end_by_channel)
            if (arg[1] < end) return buffer_fault(Error::order);
        stream_.sealed = true;
    }
    stream_.horizon = arg[1];
    return Error::none;
}

void Controller::tick_stream(uint64_t now, bool start_ready) {
    if (stream_.state != StreamState::armed && stream_.state != StreamState::running) return;
    if (now < stream_.epoch) return;
    stream_.state = StreamState::running;
    const auto elapsed_us = now - stream_.epoch;
    stream_.position = static_cast<unsigned>(elapsed_us / 1000);
    if (stream_.position >= stream_.horizon) {
        stream_.position = stream_.horizon;
        if (stream_.sealed) close_stream(StreamState::done, Stop::complete);
        else buffer_fault(Error::underrun, FaultKind::horizon);
        // Queued queries remain readable. Old playback frames fail the session check.
        return;
    }
    if (!start_ready || !stream_.size || stream_.events[stream_.head].at > stream_.position)
        return;
    const auto at = stream_.events[stream_.head].at;
    const auto late = elapsed_us - static_cast<uint64_t>(at) * 1000;
    timing.start_late_us = std::max(timing.start_late_us, late);
    if (late > stream_late_us) {
        buffer_fault(Error::underrun, FaultKind::late, late);
        return;
    }
    Mask mask = 0;
    while (stream_.size && stream_.events[stream_.head].at == at) {
        const auto& event = stream_.events[stream_.head];
        const unsigned index = event.channel - 1;
        auto& channel = channels[index];
        const auto end = stream_.epoch + static_cast<uint64_t>(event.at + event.duration) * 1000;
        if (channel.state != State::idle || now >= end) {
            buffer_fault(Error::underrun, FaultKind::event, late);
            return;
        }
        driver_.prepare(index, event.pwm);
        channel.state = State::playing;
        channel.pwm = event.pwm;
        channel.duration_ms = event.duration;
        channel.deadline = end;
        mask |= 1u << index;
        stream_.head = (stream_.head + 1) % stream_capacity;
        --stream_.size;
    }
    driver_.start(mask);
}
}
