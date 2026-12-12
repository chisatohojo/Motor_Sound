#include "control.hpp"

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
    void command(std::string_view message) {
        Command parsed;
        CHECK(parse(message, parsed) == Error::none);
        CHECK(controller.execute(parsed) == Error::none);
    }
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
    CHECK(parse("DIR 3 1", parsed) == Error::channel);
    CHECK(parse("DIR 2 2", parsed) == Error::range);
    CHECK(parse("BOGUS", parsed) == Error::command);
    CHECK(parse("STOP", parsed) == Error::none && parsed.op == Op::stop);
}

void framing() {
    LineReader line;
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
    CHECK(f.motor.running == all_channels && f.motor.starts == std::vector<Mask>{all_channels});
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
    CHECK(f.motor.running == all_channels);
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
}

int main(int argc, char** argv) {
    const struct { std::string_view name; void (*test)(); } tests[] = {
        {"midi", midi}, {"pwm", pwm}, {"limits", limits}, {"parser", parser}, {"framing", framing},
        {"independent", independent}, {"sync", sync}, {"timing", timing}, {"stop", stop},
        {"timeout", timeout}, {"disconnect", disconnect}, {"recovery", recovery}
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
