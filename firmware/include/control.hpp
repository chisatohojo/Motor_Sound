#pragma once

#include "phase1.hpp"
#include "vcm.hpp"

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
                caps, begin, add, advance, end, bstat, start, clear, diag,
                vcaps, vstatus, varm, vdisarm, vpulse, vstop, vtone };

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
    bool pending_stop() const;
    bool partial() const { return size_ || invalid_ || overflow_ || cr_; }

private:
    std::array<char, max_line> data_{};
    std::size_t size_{};
    bool cr_{};
    bool invalid_{};
    bool overflow_{};
};

class MotorDriver : public VcmDriver {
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

enum class FaultKind { horizon, late, event, rejected, timeout, usb };
struct FaultSnapshot {
    uint64_t time_us{}, heartbeat_age_us{}, late_us{};
    unsigned id{}, position_ms{}, horizon_ms{}, queued{}, next_ms{};
    FaultKind kind{};
    Error error{};
    bool has_next{};
};

struct Timing {
    uint64_t tick_us{}, ready_us{}, add_us{}, pwm_us{}, status_us{}, start_late_us{};
    unsigned rx_peak{}, tx_peak{}, tx_stalls{}, cache_hits{}, cache_misses{};
};

class Controller {
public:
    Controller(MotorDriver& driver, uint32_t clock_hz, bool watchdog_reset, unsigned session_seed = 0);
    Error execute(const Command& command);
    bool tick(bool start_ready = true);
    void disconnected();
    void record(Error value);
    StreamStatus stream_status() const;
    uint64_t now_us() const { return driver_.now_us(); }
    const std::optional<FaultSnapshot>& first_fault() const { return fault_; }
    Timing timing{};
    const Stop boot_reason;
    const unsigned boot_id;

    std::array<Channel, channel_count> channels{};
    Error error{Error::none};
    Stop last_stop;
    const uint32_t clock_hz;
    Vcm h1;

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
    Error buffer_fault(Error reason, FaultKind kind = FaultKind::rejected, uint64_t late_us = 0);
    void tick_stream(uint64_t now, bool start_ready);
    void save_fault(FaultKind kind, Error reason, uint64_t late_us = 0);
    std::optional<Pwm> cached_pwm(unsigned mhz);

    MotorDriver& driver_;
    Mask pending_sync_{};
    uint64_t lease_{};
    uint64_t last_heartbeat_{}, last_tick_{}, last_ready_{};
    bool tick_seen_{}, ready_seen_{}, fault_saved_{};
    struct PwmCacheEntry { unsigned mhz{}; Pwm pwm{}; };
    std::array<PwmCacheEntry, 32> pwm_cache_{};
    unsigned cache_cursor_{};
    std::optional<FaultSnapshot> fault_;
    Stream stream_;
};
}
