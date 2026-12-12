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
    void prepare(unsigned channel, const Pwm&) override { energized |= 1u << channel; }
    void start(Mask mask) override { playing |= mask; ++starts; }
    void stop(Mask mask) override { playing &= ~mask; energized &= ~mask; }
    void set_direction(unsigned, bool) override {}
    uint64_t now_us() const override { return clock; }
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
        } else if (input == "@DROP") {
            controller.disconnected();
            reader.reset();
            std::cout << "OK" << std::endl;
        } else if (input == "@MEASURE") {
            std::cout << driver.energized << ' ' << driver.playing << ' ' << driver.starts << std::endl;
        } else {
            for (const char byte : input) reader.push(byte);
            char response[response_buffer_size];
            const auto length = handle_line(controller, reader.push('\n'), response, sizeof(response));
            if (length < 0 || static_cast<std::size_t>(length) >= sizeof(response)) return 2;
            std::cout << response << std::flush;
        }
    }
}
