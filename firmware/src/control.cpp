#include "control.hpp"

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
    std::optional<Pwm> best;
    const double cycles16 = static_cast<double>(clock_hz) * 16;
    // Keep integer divider settings when they yield the same error; they have no divider jitter.
    for (unsigned phase = 0; phase < 2; ++phase) {
        for (unsigned div = phase ? 17 : 16; div <= 4095; div += phase ? 1 : 16) {
            if (phase && div % 16 == 0) continue;
            const double ideal = cycles16 / (div * hz);
            if (ideal > 65537 || ideal < 2) continue;
            const auto floor_counts = static_cast<unsigned>(ideal);
            for (unsigned counts = floor_counts; counts <= floor_counts + 1; ++counts) {
                if (counts > 65536) continue;
                const unsigned high = counts / 2;
                const uint64_t whole_div = div / 16;
                if (high * whole_div * 1000000 < static_cast<uint64_t>(clock_hz) * edge_guard_us)
                    continue;
                const double actual = cycles16 / (div * counts);
                if (!best || std::abs(actual - hz) < std::abs(best->actual - hz))
                    best = Pwm{div, counts - 1, high, hz, actual};
            }
        }
        if (best && best->actual == hz) break;
    }
    return best;
}

const char* error_name(Error error) {
    constexpr const char* names[] = {"NONE", "COMMAND", "SYNTAX", "CHANNEL", "RANGE", "LINE",
                                     "PWM", "TX_OVERFLOW"};
    return names[static_cast<unsigned>(error)];
}

const char* stop_name(Stop reason) {
    constexpr const char* names[] = {"BOOT", "WATCHDOG", "COMPLETE", "STOP", "TIMEOUT",
                                     "USB_LOST", "DIR"};
    return names[static_cast<unsigned>(reason)];
}

const char* state_name(State state) {
    constexpr const char* names[] = {"idle", "pending", "playing"};
    return names[static_cast<unsigned>(state)];
}

Error parse(std::string_view line, Command& command) {
    std::array<std::string_view, 5> tokens;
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
        {"SYNC", Op::sync, 4}, {"DIR", Op::dir, 3}, {"STOP", Op::stop, 1}
    };
    command = {};
    for (const auto& def : commands) {
        if (def.name != tokens[0]) continue;
        if (count != def.count) return Error::syntax;
        command.op = def.op;
        if (count == 1) return Error::none;
        unsigned channel = 1;
        if (def.op != Op::sync) {
            if (!integer(tokens[1], channel)) return Error::syntax;
            if (channel < 1 || channel > channel_count) return Error::channel;
        }
        const unsigned index = channel - 1;
        command.mask = def.op == Op::sync ? all_channels : 1u << index;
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

Controller::Controller(MotorDriver& driver, uint32_t clock, bool watchdog_reset)
    : last_stop(watchdog_reset ? Stop::watchdog : Stop::boot), clock_hz(clock), driver_(driver) {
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
    if (command.op == Op::stop) {
        stop(all_channels);
        last_stop = Stop::stop;
    } else if (command.op == Op::heartbeat) {
        lease_ = driver_.now_us() + timeout_ms * 1000;
    } else if (command.op == Op::dir) {
        stop(command.mask);
        for (unsigned i = 0; i < channel_count; ++i) {
            if (!(command.mask & (1u << i))) continue;
            driver_.set_direction(i, command.direction);
            channels[i].direction = command.direction;
        }
        last_stop = Stop::direction;
    } else if (command.op == Op::freq || command.op == Op::note || command.op == Op::sync) {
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
    if (active() && now >= lease_) {
        stop(all_channels);
        last_stop = Stop::timeout;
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
        last_stop = Stop::complete;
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
    return false;
}

void Controller::disconnected() {
    stop(all_channels);
    last_stop = Stop::usb_lost;
}
}
