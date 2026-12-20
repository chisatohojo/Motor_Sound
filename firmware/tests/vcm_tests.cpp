#include "protocol.hpp"

#include <cmath>
#include <cstdlib>
#include <iostream>
#include <string>

using namespace motor_sound;

#define CHECK(condition) do { if (!(condition)) { std::cerr << __LINE__ << ": " #condition; std::exit(1); } } while (0)

#ifdef PICO_NO_HARDWARE
#include "pio_check.hpp"
#endif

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
        off = now + ((word & 0x1fffffffu) + 2) / 2;
        ++starts;
    }
    bool pulse_finished() const override { return now >= off; }
    void burst(const Burst& b) override {
        CHECK(pins == 4);
        pins = 5;
        off = now + b.duration_us();
        ++starts;
    }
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
        CHECK(r.send("VCAPS") == "OK VCAPS 2 H1 PULSE 5 1000 2000 TONE 250 1000 10 50 8 20000 5000");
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
#ifdef PICO_NO_HARDWARE
    } else if (name == "instructions") {
        check_program();
#endif
    } else if (name == "burst") {
        r.prepare();
        CHECK(r.send("VTONE 44 440 20 2") == "OK VTONE");
        r.tick(1999);
        CHECK(io.pins == 4 && !io.starts);
        r.tick(1);
        CHECK(r.send("VSTATUS") == "OK VSTATUS 45 burst 0 1 0 NONE 440 20 2 2273");
        r.tick(4545);
        CHECK(io.pins == 5);
        r.tick(1);
        CHECK(r.send("VSTATUS") == "OK VSTATUS 46 idle 0 1 1000 COMPLETE 440 20 2 2273");
        CHECK(r.send("VTONE 44 440 20 2") == "ERR SESSION");
        r.tick(999999);
        CHECK(r.send("VARM 46") == "ERR BUSY");
        r.tick(1);
        CHECK(r.send("VARM 46") == "OK VARM 47");
        CHECK(r.send("VTONE 47 250 10 5") == "OK VTONE");
        r.tick(2000);
        io.advance(20000);
        CHECK(!io.pins && io.starts == 2);
        Controller reboot(io, 150000000, true, 54);
        CHECK(!reboot.h1.active() && !io.pins && reboot.h1.remaining_ms() == 1000);
    } else if (name == "limits") {
        for (std::string args : {"249 10 1", "1001 10 1", "440 9 1", "440 51 1", "440 20 0",
                "440 20 9", "250 10 6", "250 50 3", "380 41 5", "0 0 0", "440 20 -1", "440 20 4294967297",
                "999999999 999999999 999999999", "4294967736 20 2", "440 20 2.5"}) {
            Rig t;
            t.prepare();
            CHECK(t.send("VTONE 44 " + args).find("ERR ") == 0);
            CHECK(!t.io.pins && !t.control.h1.active());
        }
        r.prepare();
        CHECK(r.send("VTONE 44 380 40 5") == "OK VTONE");
        CHECK(r.control.h1.plan().on_us() == 5000);
    } else if (name == "matrix") {
        unsigned accepted = 0;
        for (unsigned hz = 250; hz <= 1000; ++hz) {
            const unsigned ticks = std::lround(1e6 / hz);
            CHECK(std::abs(1e6 / ticks - hz) < .5);
            for (unsigned d = 10; d <= 50; ++d) for (unsigned n = 1; n <= 8; ++n) {
                Rig test;
                test.prepare();
                const auto result = test.control.h1.tone(44, hz, d, n);
                const bool valid = n * 1e6 / hz <= 20000 && n * ticks <= 20000 &&
                                   n * d * ((ticks - 100) / 100) <= 5000;
                CHECK(result == (valid ? Error::none : Error::range));
                CHECK(test.io.pins == (valid ? 4u : 0u));
                accepted += valid;
            }
        }
        std::cout << accepted << " admissible bursts" << std::endl;
    } else if (name == "interrupt") {
        for (unsigned when : {1999u, 2000u, 5000u}) {
            for (std::string op : {"VSTOP", "VDISARM", "STOP", "USB", "TX", "VTONE 44 440 20 2", "BEGIN"}) {
                Rig t;
                t.prepare();
                CHECK(t.send("VTONE 44 440 20 2") == "OK VTONE");
                t.tick(when);
                if (op == "USB") t.control.disconnected();
                else if (op == "TX") t.control.record(Error::tx_overflow);
                else t.send(op);
                CHECK(!t.io.pins && !t.control.h1.active());
                t.tick(2000000);
                CHECK(t.io.starts == (when < 2000 ? 0u : 1u));
                CHECK(t.send("VTONE 44 440 20 2") == "ERR SESSION");
            }
        }
        r.prepare();
        r.tick(997000);
        r.send("VTONE 44 440 20 2");
        r.tick(2000);
        r.tick(1000);
        CHECK(!io.pins && std::string(r.control.h1.reason()) == "TIMEOUT");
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
