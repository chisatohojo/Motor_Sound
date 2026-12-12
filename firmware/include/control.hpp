#pragma once

#include "phase1.hpp"

#include <array>
#include <optional>
#include <string_view>

namespace motor_sound {
using Mask = unsigned;
inline constexpr Mask all_channels = (1u << channel_count) - 1;

struct Pwm {
    unsigned div16{};
    unsigned top{};
    unsigned level{};
    double requested{};
    double actual{};
};

double midi_hz(unsigned note);
std::optional<Pwm> plan_pwm(uint32_t clock_hz, double hz);

enum class Error { none, command, syntax, channel, range, line, pwm, tx_overflow,
                   session, busy, order, buffer_full, underrun };
const char* error_name(Error error);
enum class Stop { boot, watchdog, complete, stop, timeout, usb_lost, direction, buffer };
const char* stop_name(Stop reason);
enum class State { idle, pending, playing };
const char* state_name(State state);

enum class Op { ping, version, status, heartbeat, note, freq, sync, dir, stop,
                caps, begin, add, advance, end, bstat, start, clear };

struct Command {
    Op op{};
    Mask mask{};
    std::array<double, channel_count> hz{};
    std::array<unsigned, channel_count> duration{};
    bool direction{};
    std::array<unsigned, 5> args{};
};

Error parse(std::string_view line, Command& command);

class LineReader {
public:
    struct Result {
        bool ready{};
        Error error{};
        std::string_view line{};
    };
    Result push(char byte);
    void reset();

private:
    std::array<char, max_line> data_{};
    std::size_t size_{};
    bool cr_{};
    bool invalid_{};
    bool overflow_{};
};

class MotorDriver {
public:
    virtual ~MotorDriver() = default;
    virtual void prepare(unsigned channel, const Pwm& pwm) = 0;
    virtual void start(Mask mask) = 0;
    virtual void stop(Mask mask) = 0;
    virtual void set_direction(unsigned channel, bool direction) = 0;
    virtual uint64_t now_us() const = 0;
};

struct Channel {
    State state{State::idle};
    bool direction{};
    Pwm pwm{};
    unsigned duration_ms{};
    uint64_t deadline{};
};

enum class StreamState { idle, filling, armed, running, done, stopped, fault };
const char* stream_name(StreamState state);

struct StreamStatus {
    unsigned id{};
    StreamState state{StreamState::idle};
    unsigned position_ms{};
    unsigned horizon_ms{};
    unsigned free{stream_capacity};
};

class Controller {
public:
    Controller(MotorDriver& driver, uint32_t clock_hz, bool watchdog_reset, unsigned session_seed = 0);
    Error execute(const Command& command);
    bool tick(bool start_ready = true);
    void disconnected();
    void record(Error value);
    StreamStatus stream_status() const;

    std::array<Channel, channel_count> channels{};
    Error error{Error::none};
    Stop last_stop;
    const uint32_t clock_hz;

private:
    struct Event {
        unsigned at{};
        unsigned channel{};
        unsigned duration{};
        Pwm pwm{};
    };

    struct Stream {
        std::array<Event, stream_capacity> events{};
        std::array<unsigned, channel_count> end_by_channel{};
        unsigned head{}, size{}, id{}, horizon{}, position{};
        unsigned last_at{}, last_channel{};
        uint64_t epoch{};
        bool sealed{};
        StreamState state{StreamState::idle};

        bool open() const;
    };

    void stop(Mask mask);
    Mask active() const;
    Error stream_command(const Command& command);
    void close_stream(StreamState state, Stop reason);
    Error buffer_fault(Error reason);
    bool tick_stream(uint64_t now, bool start_ready);

    MotorDriver& driver_;
    Mask pending_sync_{};
    uint64_t lease_{};
    Stream stream_;
};
}
