#include "control.hpp"
#include "protocol.hpp"

#include <chrono>
#include <cmath>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <string>
#include <vector>

using namespace motor_sound;

#define CHECK(expression) do { \
    if (!(expression)) { \
        std::cerr << __LINE__ << ": " << #expression << '\n'; \
        std::exit(1); \
    } \
} while (false)

namespace {
struct FakeDriver final : MotorDriver {
    Mask energized{}, running{};
    uint64_t clock{};
    std::vector<Mask> starts;
    std::array<bool, channel_count> directions{};

    void prepare(unsigned channel, const Pwm&) override {
        CHECK(!(running & (1u << channel)));
        energized |= 1u << channel;
    }
    void start(Mask mask) override {
        CHECK((mask & energized) == mask);
        running |= mask;
        starts.push_back(mask);
    }
    void stop(Mask mask) override {
        running &= ~mask;
        energized &= ~mask;
    }
    void set_direction(unsigned channel, bool value) override {
        CHECK(!(energized & (1u << channel)));
        directions[channel] = value;
    }
    uint64_t now_us() const override { return clock; }
};

struct Fixture {
    FakeDriver motor;
    Controller controller{motor, 150000000, false};
    Error send(std::string_view message) {
        Command parsed;
        CHECK(parse(message, parsed) == Error::none);
        return controller.execute(parsed);
    }
    void command(std::string_view message) { CHECK(send(message) == Error::none); }
    void at(uint64_t time) {
        motor.clock = time;
        controller.tick();
    }
};

void midi() {
    CHECK(midi_hz(69) == 440);
    CHECK(midi_hz(81) == 880);
    CHECK(midi_hz(57) == 220);
    CHECK(std::abs(midi_hz(60) - 261.6255653) < 1e-6);
}

void pwm() {
    for (auto clock : {125000000u, 150000000u}) {
        for (double hz : {50.0, 65.0, 82.0, 262.0, midi_hz(60), 440.0, 879.999, 1000.0}) {
            const auto plan = plan_pwm(clock, hz);
            CHECK(plan);
            CHECK(plan->div16 >= 16 && plan->div16 <= 4095);
            CHECK(plan->top <= 65535 && plan->level == (plan->top + 1) / 2);
            CHECK(plan->requested == hz);
            CHECK(plan->actual == 16.0 * clock / (plan->div16 * (plan->top + 1)));
            CHECK(std::abs(plan->actual - hz) / hz < 0.00002);
            CHECK(plan->level * (plan->div16 / 16) * 1e6 / clock >= edge_guard_us);
        }
    }
    CHECK(!plan_pwm(0, 440));
    CHECK(!plan_pwm(150000000, std::numeric_limits<double>::quiet_NaN()));
}

std::optional<Pwm> exhaustive_pwm(unsigned clock, double hz) {
    std::optional<Pwm> best;
    const double cycles16 = clock * 16.0;
    for (unsigned phase = 0; phase < 2; ++phase) {
        for (unsigned div = phase ? 17 : 16; div <= 4095; div += phase ? 1 : 16) {
            if (phase && div % 16 == 0) continue;
            const double ideal = cycles16 / (div * hz);
            if (ideal > 65537 || ideal < 2) continue;
            const auto base = static_cast<unsigned>(ideal);
            for (unsigned counts = base; counts <= base + 1; ++counts) {
                if (counts > 65536 || (counts / 2) * uint64_t(div / 16) * 1000000 < uint64_t(clock) * edge_guard_us)
                    continue;
                const double actual = cycles16 / (div * counts);
                if (!best || std::abs(actual - hz) < std::abs(best->actual - hz))
                    best = Pwm{div, counts - 1, counts / 2, hz, actual};
            }
        }
        if (best && best->actual == hz) break;
    }
    return best;
}

void pwm_equivalence() {
    std::vector<double> frequencies{50, 50.001, 999.999, 1000};
    for (unsigned midi = 0; midi <= 127; ++midi) {
        const auto hz = midi_hz(midi);
        if (hz >= min_hz && hz <= max_hz) frequencies.push_back(hz);
    }
    uint32_t seed = 901;
    for (unsigned i = 0; i < 1500; ++i) {
        seed = seed * 1664525u + 1013904223u;
        frequencies.push_back((50000 + seed % 950001) / 1000.0);
    }
    for (auto clock : {125000000u, 150000000u}) {
        for (auto hz : frequencies) {
            const auto old = exhaustive_pwm(clock, hz);
            const auto next = plan_pwm(clock, hz);
            CHECK(old && next);
            CHECK(old->div16 == next->div16 && old->top == next->top && old->level == next->level);
        }
    }
    const auto measure = [&frequencies](auto planner) {
        const auto began = std::chrono::steady_clock::now();
        unsigned checksum = 0;
        for (auto hz : frequencies) checksum += planner(150000000, hz)->top;
        return std::make_pair(std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::steady_clock::now() - began).count(), checksum);
    };
    const auto old = measure(exhaustive_pwm), next = measure(plan_pwm);
    CHECK(old.second == next.second);
    std::cout << "native " << frequencies.size() << " inputs old_us=" << old.first
              << " new_us=" << next.first << '\n';
}

void limits() {
    Command parsed;
    CHECK(parse("FREQ 1 50 1", parsed) == Error::none);
    CHECK(parse("FREQ 2 1000 5000", parsed) == Error::none);
    CHECK(parse("FREQ 1 49.999 1", parsed) == Error::range);
    CHECK(parse("FREQ 1 1000.001 1", parsed) == Error::range);
    CHECK(parse("FREQ 1 440 0", parsed) == Error::range);
    CHECK(parse("FREQ 1 440 5001", parsed) == Error::range);
    CHECK(parse("NOTE 1 127 5000", parsed) == Error::range);
    CHECK(parse("NOTE 1 128 1", parsed) == Error::range);
    CHECK(!plan_pwm(150000000, 1001));
}

void parser() {
    Command parsed;
    CHECK(parse("  NOTE\t1 69 1000 ", parsed) == Error::none);
    CHECK(parsed.op == Op::note && parsed.hz[0] == 440 && parsed.duration[0] == 1000);
    CHECK(parse("SYNC 262 330.5 75", parsed) == Error::none);
    CHECK(parsed.mask == 3 && parsed.hz[0] == 262 && parsed.hz[1] == 330.5);
    CHECK(parsed.duration[0] == 75 && parsed.duration[1] == 75);
    CHECK(parse("DIR 2 1", parsed) == Error::none && parsed.mask == 2 && parsed.direction);
    for (auto invalid : {"", "STOP trailing", "NOTE 1 69", "FREQ 1 NaN 1", "FREQ 1 1e3 1",
                         "FREQ 1 440.0.0 1", "FREQ 1 -440 1", "FREQ 1 440 1234567890"})
        CHECK(parse(invalid, parsed) == Error::syntax);
    CHECK(parse("FREQ 0 440 1", parsed) == Error::channel);
    CHECK(parse("DIR 5 1", parsed) == Error::channel);
    CHECK(parse("DIR 2 2", parsed) == Error::range);
    CHECK(parse("BOGUS", parsed) == Error::command);
    CHECK(parse("STOP", parsed) == Error::none && parsed.op == Op::stop);
}

void framing() {
    LineReader line;
    for (auto byte : std::string_view(" STOP \r")) line.push(byte);
    CHECK(line.pending_stop());
    CHECK(line.push('\n').ready && !line.pending_stop());
    for (auto byte : std::string_view("STA")) line.push(byte);
    CHECK(!line.pending_stop());
    line.reset();
    for (unsigned i = 0; i < max_line; ++i) CHECK(!line.push(' ').ready);
    CHECK(!line.push('\r').ready);
    const auto full = line.push('\n');
    CHECK(full.ready && full.error == Error::none && full.line.size() == max_line);
    for (unsigned i = 0; i < max_line + 1; ++i) CHECK(!line.push('X').ready);
    CHECK(line.push('\n').error == Error::line);
    for (char ch : std::string("STOP")) CHECK(!line.push(ch).ready);
    CHECK(line.push('\n').line == "STOP");
    line.push('\0');
    CHECK(line.push('\n').error == Error::syntax);
    line.push('\r');
    line.push('X');
    CHECK(line.push('\n').error == Error::syntax);
    line.push('X');
    line.reset();
    CHECK(line.push('\n').line.empty());
}

void independent() {
    Fixture f;
    f.command("FREQ 1 440 100");
    f.at(20000);
    f.command("FREQ 2 330 200");
    f.at(40000);
    CHECK(f.motor.running == 3);
    f.command("FREQ 1 262 100");
    CHECK(f.motor.running == 2 && f.controller.channels[0].pwm.requested == 262);
    f.at(60000);
    CHECK(f.motor.running == 3);
    f.command("DIR 1 1");
    CHECK(f.motor.running == 2 && f.motor.energized == 2 && f.motor.directions[0]);
    CHECK(f.controller.channels[1].pwm.requested == 330);
}

void sync() {
    Fixture f;
    f.command("SYNC 262 330 500");
    f.at(settle_us - 1);
    CHECK(f.motor.running == 0);
    f.at(settle_us);
    CHECK(f.motor.running == 3 && f.motor.starts == std::vector<Mask>{3});
    CHECK(f.controller.channels[0].deadline == f.controller.channels[1].deadline);

    Fixture replacement;
    replacement.command("SYNC 262 330 500");
    replacement.command("FREQ 2 440 50");
    replacement.at(settle_us);
    CHECK(replacement.motor.running == 2 && replacement.motor.energized == 2);
}

void timing() {
    Fixture f;
    f.command("NOTE 1 69 1");
    f.motor.clock = settle_us + 1000;
    f.controller.tick(false);
    CHECK(f.motor.running == 0);
    f.controller.tick();
    CHECK(f.motor.running == 1);
    f.at(settle_us + 1999);
    CHECK(f.motor.running == 1);
    f.at(settle_us + 2000);
    CHECK(f.motor.running == 0 && f.motor.energized == 0);
    CHECK(f.controller.last_stop == Stop::complete);
    CHECK(f.controller.channels[0].pwm.requested == 440);
}

void stop() {
    Fixture f;
    f.command("SYNC 262 330 5000");
    f.at(settle_us);
    f.command("STOP");
    CHECK(f.motor.running == 0 && f.motor.energized == 0);
    CHECK(f.controller.last_stop == Stop::stop);
    f.command("SYNC 262 330 5000");
    f.command("STOP");
    f.at(settle_us * 3);
    CHECK(f.motor.starts.size() == 1 && f.motor.energized == 0);
}

void timeout() {
    Fixture f;
    f.command("SYNC 262 330 5000");
    f.at(settle_us);
    f.at(250000);
    f.command("HEARTBEAT");
    f.at(1249999);
    CHECK(f.motor.running == 3);
    f.command("FREQ 1 440 5000");
    f.command("STATUS");
    f.motor.clock = 1250000;
    CHECK(f.controller.tick());
    CHECK(f.motor.running == 0 && f.motor.energized == 0);
    CHECK(f.controller.last_stop == Stop::timeout);
    f.command("HEARTBEAT");
    f.at(1500000);
    CHECK(f.motor.running == 0);
}

void disconnect() {
    Fixture f;
    f.command("SYNC 262 330 5000");
    f.at(settle_us);
    f.command("FREQ 2 440 5000");
    f.controller.disconnected();
    CHECK(f.controller.last_stop == Stop::usb_lost);
    CHECK(f.motor.running == 0 && f.motor.energized == 0);
    f.at(settle_us * 2);
    CHECK(f.motor.starts.size() == 1);
}

void recovery() {
    FakeDriver motor;
    motor.running = motor.energized = all_channels;
    Controller controller{motor, 150000000, true};
    CHECK(controller.last_stop == Stop::watchdog);
    CHECK(motor.energized == 0 && motor.running == 0);
    controller.tick();
    CHECK(motor.starts.empty() && controller.channels[0].state == State::idle &&
          controller.channels[1].state == State::idle);
}

void stream_buffer() {
    Fixture f;
    f.command("BEGIN");
    for (unsigned i = 0; i < stream_capacity; ++i)
        f.command("ADD 1 " + std::to_string(i * 2) + " 1 440000 1");
    CHECK(f.controller.stream_status().free == 0);
    f.command("ADV 1 200");
    f.command("START 1");
    f.at(stream_lead_ms * 1000);
    CHECK(f.motor.running == 1 && f.controller.stream_status().free == 1);
    f.command("ADD 1 300 2 330000 10");
    CHECK(f.controller.stream_status().free == 0);
    CHECK(f.send("ADD 1 320 2 330000 1") == Error::buffer_full);
    CHECK(f.controller.stream_status().free == stream_capacity && !f.motor.energized);
}

void stream_order() {
    for (const char* update : {"ADD 1 0 1 440000 1", "ADD 1 0 2 440000 1",
                               "ADD 1 5 2 440000 5", "END 1 9"}) {
        Fixture f;
        f.command("BEGIN");
        f.command("ADD 1 0 2 440000 10");
        CHECK(f.send(update) == Error::order);
        CHECK(f.controller.stream_status().state == StreamState::fault);
    }
    Fixture f;
    f.command("BEGIN");
    f.command("ADV 1 100");
    CHECK(f.send("ADD 1 99 1 440000 1") == Error::order);
    CHECK(f.controller.error == Error::order);
}

void stream_sync() {
    Fixture f;
    f.command("BEGIN");
    f.command("ADD 1 0 1 262000 30");
    f.command("ADD 1 0 2 330000 100");
    f.command("ADD 1 30 1 440000 30");
    f.command("END 1 125");
    f.command("START 1");
    const auto epoch = stream_lead_ms * 1000;
    f.at(epoch - 1);
    CHECK(f.motor.energized == 0);
    f.at(epoch);
    CHECK(f.motor.starts == std::vector<Mask>{3} && f.motor.running == 3);
    f.at(epoch + 30000);
    CHECK(f.motor.starts[1] == 1 && f.motor.running == 3);
    f.at(epoch + 60000);
    CHECK(f.motor.running == 2);
    f.at(epoch + 100000);
    CHECK(f.motor.running == 0 && f.motor.energized == 0 && f.controller.stream_status().state == StreamState::running);
    f.motor.clock = epoch + 125000;
    CHECK(!f.controller.tick(false));
    CHECK(f.controller.stream_status().state == StreamState::done);
    CHECK(f.controller.last_stop == Stop::complete && f.controller.stream_status().position_ms == 125);
}

void stream_horizon() {
    Fixture f;
    f.command("BEGIN");
    CHECK(f.send("START 1") == Error::busy);
    f.command("ADD 1 0 2 330000 400");
    f.command("ADV 1 150");
    f.command("START 1");
    f.at(stream_lead_ms * 1000);
    CHECK(f.motor.energized != 0);
    f.motor.clock = (stream_lead_ms + 150) * 1000;
    CHECK(!f.controller.tick(false));
    CHECK(f.controller.stream_status().state == StreamState::fault);
    CHECK(f.controller.error == Error::underrun && f.motor.energized == 0);

    Fixture silent;
    silent.command("BEGIN");
    silent.command("END 1 300");
    silent.command("START 1");
    silent.at((stream_lead_ms + 80) * 1000);
    CHECK(silent.controller.stream_status().state == StreamState::running && silent.motor.running == 0);
    silent.at((stream_lead_ms + 300) * 1000);
    CHECK(silent.controller.stream_status().state == StreamState::done);
}

void stream_stop() {
    Fixture f;
    f.command("BEGIN");
    f.command("ADD 1 100 1 440000 100");
    f.command("END 1 200");
    f.command("START 1");
    f.command("STOP");
    CHECK(f.controller.stream_status().state == StreamState::stopped);
    CHECK(f.controller.stream_status().free == stream_capacity);
    f.command("BEGIN");
    CHECK(f.send("ADD 1 0 1 440000 1") == Error::session);
    CHECK(f.send("CLEAR 1") == Error::session);
    f.command("CLEAR 2");
    f.at(300000);
    CHECK(f.motor.starts.empty() && f.motor.energized == 0);
}

void stream_timeout() {
    Fixture f;
    f.command("BEGIN");
    f.command("ADD 1 0 1 440000 5000");
    f.command("END 1 5000");
    f.command("START 1");
    f.at(stream_lead_ms * 1000);
    f.at(300000);
    f.command("HEARTBEAT");
    f.at(1299999);
    CHECK(f.motor.running == 1);
    f.at(1300000);
    CHECK(!f.motor.energized && f.controller.last_stop == Stop::timeout);
    CHECK(f.send("START 1") == Error::session);
}

void stream_usb() {
    Fixture f;
    f.command("BEGIN");
    f.command("ADD 1 0 1 440000 200");
    f.command("END 1 200");
    f.command("START 1");
    f.at(stream_lead_ms * 1000);
    f.controller.disconnected();
    CHECK(f.controller.last_stop == Stop::usb_lost && f.controller.stream_status().free == stream_capacity);
    CHECK(f.motor.energized == 0);
    f.command("PING");
    f.command("HEARTBEAT");
    f.at(400000);
    CHECK(f.motor.starts.size() == 1);
    CHECK(f.send("START 1") == Error::session);
}

void stream_compat() {
    Fixture f;
    f.command("CAPS");
    f.command("BSTAT");
    f.command("SYNC 262 330 100");
    CHECK(f.send("BEGIN") == Error::busy);
    f.command("STOP");
    f.command("BEGIN");
    CHECK(f.send("FREQ 1 440 100") == Error::busy);
    CHECK(f.send("DIR 1 1") == Error::busy);
    CHECK(f.send("ADD 1 0 1 440000 5001") == Error::range);
    f.command("DIR 1 1");
    f.command("NOTE 1 69 100");
    f.at(settle_us);
    CHECK(f.motor.running == 1 && f.motor.directions[0]);
}

void four_channels() {
    Fixture f;
    CHECK(channel_count == 4 && f.motor.energized == 0);
    for (unsigned i = 1; i <= 4; ++i) {
        f.command("DIR " + std::to_string(i) + " 1");
        f.command("FREQ " + std::to_string(i) + " " + std::to_string(200 * i) + " 100");
    }
    f.at(settle_us);
    CHECK(f.motor.running == 15);
    for (unsigned i = 0; i < 4; ++i)
        CHECK(f.motor.directions[i] && f.controller.channels[i].pwm.requested == 200 * (i + 1));
    f.command("DIR 3 0");
    CHECK(f.motor.running == 11 && f.motor.energized == 11);
    f.command("SYNC 262 330 100");
    CHECK(f.motor.running == 8);
    f.command("STOP");
    CHECK(f.motor.running == 0 && f.motor.energized == 0);
}

void four_status() {
    Fixture f;
    f.command("BEGIN");
    for (unsigned i = 1; i <= 4; ++i)
        f.command("ADD 1 0 " + std::to_string(i) + " " + std::to_string(950000 + i * 193) + " 5000");
    f.command("END 1 5000");
    f.command("START 1");
    f.at(stream_lead_ms * 1000);
    CHECK(f.motor.starts == std::vector<Mask>{15});
    const LineReader::Result query{true, Error::none, "STATUS"};
    char buffer[response_buffer_size];
    const auto size = handle_line(f.controller, query, buffer, sizeof(buffer));
    CHECK(size > 600 && static_cast<unsigned>(size) < sizeof(buffer));
    CHECK(std::string_view(buffer, size).find("\"channel\":4") != std::string_view::npos);
    CHECK(handle_line(f.controller, query, buffer, static_cast<std::size_t>(size) + 1) == size);
    CHECK(handle_line(f.controller, query, buffer, static_cast<std::size_t>(size)) < 0);
    f.controller.disconnected();
    CHECK(!f.motor.running && !f.motor.energized && f.controller.stream_status().free == stream_capacity);
}
}

int main(int argc, char** argv) {
    const struct { std::string_view name; void (*test)(); } tests[] = {
        {"midi", midi}, {"pwm", pwm}, {"pwm_equivalence", pwm_equivalence}, {"limits", limits},
        {"parser", parser}, {"framing", framing},
        {"independent", independent}, {"sync", sync}, {"timing", timing}, {"stop", stop},
        {"timeout", timeout}, {"disconnect", disconnect}, {"recovery", recovery},
        {"stream_buffer", stream_buffer}, {"stream_order", stream_order}, {"stream_sync", stream_sync},
        {"stream_horizon", stream_horizon}, {"stream_stop", stream_stop}, {"stream_timeout", stream_timeout},
        {"stream_usb", stream_usb}, {"stream_compat", stream_compat},
        {"four_channels", four_channels}, {"four_status", four_status}
    };
    if (argc != 2) return 1;
    for (const auto& test : tests) {
        if (test.name == argv[1]) {
            test.test();
            return 0;
        }
    }
    return 1;
}
