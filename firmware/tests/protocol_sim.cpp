#include "protocol.hpp"

#include <iostream>
#include <string>

using namespace motor_sound;

namespace {
class SimulatedMotors final : public MotorDriver {
public:
    uint64_t clock{};
    Mask energized{}, playing{};
    unsigned starts{};
    std::array<unsigned, channel_count> notes{};
    void prepare(unsigned channel, const Pwm&) override { energized |= 1u << channel; }
    void start(Mask mask) override {
        playing |= mask;
        ++starts;
        for (unsigned i = 0; i < channel_count; ++i)
            if (mask & (1u << i)) ++notes[i];
    }
    void stop(Mask mask) override { playing &= ~mask; energized &= ~mask; }
    void set_direction(unsigned, bool) override {}
    uint64_t now_us() const override { return clock; }
    uint64_t off{};
    unsigned bridge{}, pulses{};
    void sleep_bridge() override { bridge = 0; }
    void wake_bridge() override { bridge = 4; }
    void one_shot(bool reverse, unsigned width) override {
        bridge = reverse ? 6 : 5;
        off = clock + width;
        ++pulses;
    }
    bool pulse_finished() const override { return clock >= off; }
    void burst(const Burst& plan) override {
        bridge = 5;
        off = clock + plan.duration_us();
        ++pulses;
    }
};
}

int main() {
    SimulatedMotors driver;
    Controller controller(driver, 150000000, false, 42);
    LineReader reader;
    std::string input;
    while (std::getline(std::cin, input)) {
        // The test advances simulated time without sending serial traffic or heartbeats.
        if (input.rfind("@TIME ", 0) == 0) {
            const auto target = std::stoull(input.substr(6)) * 1000;
            while (driver.clock < target) {
                driver.clock += 1000;
                controller.tick();
            }
            std::cout << "OK" << std::endl;
        } else if (input.rfind("@GAP ", 0) == 0) {
            // Jump to absolute microseconds without servicing the scheduler in between.
            const auto target = std::stoull(input.substr(5));
            if (target < driver.clock) return 3;
            driver.clock = target;
            controller.tick(false);
            std::cout << "OK" << std::endl;
        } else if (input == "@TICK") {
            controller.tick();
            std::cout << "OK" << std::endl;
        } else if (input == "@DROP") {
            controller.disconnected();
            reader.reset();
            std::cout << "OK" << std::endl;
        } else if (input == "@TX_FULL") {
            controller.record(Error::tx_overflow);
            std::cout << "OK" << std::endl;
        } else if (input == "@H1") {
            std::cout << driver.bridge << ' ' << driver.pulses << std::endl;
        } else if (input == "@MEASURE") {
            std::cout << driver.energized << ' ' << driver.playing << ' ' << driver.starts << std::endl;
        } else if (input == "@COUNTS") {
            for (auto count : driver.notes) std::cout << count << ' ';
            std::cout << std::endl;
        } else {
            for (const char byte : input) reader.push(byte);
            char response[response_buffer_size];
            const auto length = handle_line(controller, reader.push('\n'), response, sizeof(response));
            if (length < 0 || static_cast<std::size_t>(length) >= sizeof(response)) return 2;
            std::cout << response << std::flush;
        }
    }
}
