#include "protocol.hpp"

#include <cmath>
#include <cstdlib>
#include <iostream>
#include <string>

using namespace motor_sound;

#define CHECK(condition) do { if (!(condition)) { std::cerr << __LINE__ << ": " #condition; std::exit(1); } } while (0)

struct Mock : MotorDriver {
    uint64_t now{}, off{};
    unsigned pins{7}, starts{}, step{}, writes{};
    void prepare(unsigned channel, const Pwm&) override { step |= 1u << channel; }
    void start(Mask mask) override { step |= mask; }
    void stop(Mask mask) override { step &= ~mask; }
    void set_direction(unsigned, bool) override {}
    uint64_t now_us() const override { return now; }
    void sleep_bridge() override { pins = 0; ++writes; }
    void wake_bridge() override { CHECK(!pins); pins = 4; }
    void one_shot(bool reverse, unsigned us) override {
        CHECK(pins == 4 && us >= 1000 && us <= 5000);
        const auto word = Vcm::shot_word(reverse, us);
        pins = word >> 29;
        off = now + (word & 0x1fffffffu) + 2;
        ++starts;
    }
    bool pulse_finished() const override { return now >= off; }
    void advance(unsigned us) {
        now += us;
        if ((pins & 3) && now >= off) pins = 0; // independent PIO
    }
};

struct Rig {
    Mock io;
    Controller control{io, 150000000, false, 42};
    std::string send(const std::string& line) {
        char reply[response_buffer_size];
        const auto length = handle_line(control, {true, Error::none, line}, reply, sizeof(reply));
        CHECK(length > 0 && size_t(length) < sizeof(reply));
        return std::string(reply, length - 1);
    }
    void tick(unsigned us, bool ready = true) { io.advance(us); control.tick(ready); }
    void prepare() {
        CHECK(io.pins == 0);
        tick(1000000);
        CHECK(send("VARM 43") == "OK VARM 44");
        CHECK(io.pins == 0);
    }
};

int main(int argc, char** argv) {
    CHECK(argc == 2);
    const std::string name = argv[1];
    Rig r;
    auto& io = r.io;
    if (name == "boot") {
        CHECK(io.pins == 0 && !r.control.h1.active());
        CHECK(r.send("VCAPS") == "OK VCAPS 1 H1 PULSE 5 1000 2000");
        CHECK(r.send("VARM 43") == "ERR BUSY");
        CHECK(r.send("VPULSE 43 0 1") == "ERR SESSION");
        io.pins = 6;
        Controller reboot(io, 150000000, true, 99);
        CHECK(io.pins == 0 && std::string(reboot.h1.reason()) == "WATCHDOG");
        CHECK(reboot.h1.remaining_ms() == 1000 && !reboot.h1.active());
    } else if (name == "timing") {
        r.prepare();
        CHECK(r.send("VPULSE 44 0 1") == "OK VPULSE");
        r.tick(1999);
        CHECK(io.pins == 4);
        r.tick(1, false);
        CHECK(io.pins == 4);
        r.tick(0);
        CHECK(io.pins == 5);
        r.tick(999);
        CHECK(io.pins == 5);
        r.tick(1);
        CHECK(io.pins == 0 && !r.control.h1.active());
        CHECK(r.send("VPULSE 44 0 1") == "ERR SESSION");
        r.tick(999999);
        CHECK(r.send("VARM 46") == "ERR BUSY");
        r.tick(1);
        CHECK(r.send("VARM 46") == "OK VARM 47");
        CHECK(r.send("VPULSE 47 1 5") == "OK VPULSE");
        r.tick(2000);
        CHECK(io.pins == 6);
        io.advance(4999);
        CHECK(io.pins == 6);
        io.advance(1);
        CHECK(io.pins == 0 && io.starts == 2);
        r.tick(200000);
        CHECK(!r.control.h1.active() && io.step == 0);
    } else if (name == "abort") {
        for (auto during : {500u, 2000u}) {
            for (std::string op : {"VSTOP", "VDISARM", "STOP", "USB", "TX", "VPULSE 44 0 1", "?"}) {
                Rig test;
                test.prepare();
                CHECK(test.send("VPULSE 44 0 5") == "OK VPULSE");
                test.tick(during);
                if (op == "USB") test.control.disconnected();
                else if (op == "TX") test.control.record(Error::tx_overflow);
                else test.send(op);
                CHECK(test.io.pins == 0 && !test.control.h1.active());
                test.tick(2000000);
                CHECK(test.send("VARM 43") == "ERR SESSION");
                CHECK(test.io.starts == (during == 500 ? 0u : 1u));
            }
        }
    } else if (name == "fault") {
        r.prepare();
        r.tick(1000000);
        CHECK(!r.control.h1.active() && std::string(r.control.h1.reason()) == "TIMEOUT");
        for (std::string bad : {"VPULSE 44 2 1", "VPULSE 44 0 0", "VPULSE 44 1 6", "VPULSE 44 0 -1",
                                "VPULSE 44 1 1.5", "VARM 43", "VTONE 44 440 100", "VSWEEP"}) {
            Rig test;
            test.prepare();
            CHECK(test.send(bad).find("ERR ") == 0);
            CHECK(!test.control.h1.active() && test.io.pins == 0);
        }
        Rig late;
        late.prepare();
        late.send("VPULSE 44 1 1");
        late.tick(12001);
        CHECK(late.io.starts == 0 && late.io.pins == 0);
    } else if (name == "waveform") {
        for (unsigned mhz : {10000u, 73120u, 261626u, 440000u, 880000u, 1000000u}) {
            for (auto cycles : {1u, 4u, 12u}) {
                auto wave = VcmWaveform::tone(mhz, cycles, 40);
                const unsigned half = wave.half_us;
                CHECK(std::abs(2. * half - 1e9 / mhz) <= 1.);
                CHECK(wave.sample(0) == 1 && wave.sample(half) == -1);
                CHECK(wave.sample(20) == 0 && wave.sample(50) == 1);
                for (unsigned i = 0; i < half; ++i) {
                    CHECK(wave.sample(i) == -wave.sample(i + half));
                    if (i >= half - 50) CHECK(wave.sample(i) == 0);
                }
                CHECK(wave.sample(2 * half * cycles) == 0);
            }
        }
        CHECK(VcmWaveform::tone(0, 4, 50).sample(0) == 0);
        CHECK(io.pins == 0 && io.starts == 0);
    } else if (name == "exclusive") {
        r.prepare();
        CHECK(r.send("BEGIN") == "ERR BUSY" && !io.step);
        CHECK(r.send("BEGIN") == "OK BEGIN 43");
        CHECK(r.send("VARM 45") == "ERR BUSY");
        CHECK(r.send("BSTAT").find("43 filling") != std::string::npos);
        r.send("STOP");
        CHECK(r.send("FREQ 3 440 50") == "OK FREQ");
        CHECK(r.send("VARM 46") == "ERR BUSY");
        CHECK(r.send("VSTOP") == "OK VSTOP" && io.step == 4);
        CHECK(r.send("STOP") == "OK STOP" && io.step == 0);
        CHECK(r.send("CAPS").find("OK CAPS 1 4 128 ") == 0);
    } else return 2;
}
