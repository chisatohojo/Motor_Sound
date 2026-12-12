#include "control.hpp"

#include "hardware/clocks.h"
#include "hardware/pwm.h"
#include "hardware/watchdog.h"
#include "pico/rand.h"
#include "pico/stdlib.h"
#include "tusb.h"

#include <cstdio>
#include <cstring>

using namespace motor_sound;

namespace {
struct Pins { unsigned step, dir, enable, slice; };
constexpr std::array<Pins, channel_count> pins{{{0, 1, 2, 0}, {4, 5, 6, 2}}};
static_assert(pins[0].slice == (pins[0].step >> 1) && pins[1].slice == (pins[1].step >> 1));
static_assert(pins[0].slice != pins[1].slice);

void output(unsigned pin, bool value) {
    gpio_init(pin);
    gpio_disable_pulls(pin);
    gpio_put(pin, value);
    gpio_set_dir(pin, GPIO_OUT);
}

class PicoMotors final : public MotorDriver {
public:
    PicoMotors() {
        for (auto pin : pins) output(pin.enable, true);
        for (auto pin : pins) {
            output(pin.step, false);
            output(pin.dir, false);
            gpio_set_function(pin.step, GPIO_FUNC_PWM);
            gpio_set_outover(pin.step, GPIO_OVERRIDE_LOW);
        }
    }

    void prepare(unsigned channel, const Pwm& plan) override {
        const auto pin = pins[channel];
        auto zero_duty = pwm_get_default_config();
        // A disabled comparator can retain its last value. Clock it with zero duty
        // under the GPIO override, then keep the counter in the low region.
        pwm_init(pin.slice, &zero_duty, true);
        busy_wait_us_32(edge_guard_us);
        pwm_set_enabled(pin.slice, false);
        pwm_set_wrap(pin.slice, plan.top);
        pwm_set_clkdiv_int_frac4(pin.slice, plan.div16 / 16, plan.div16 % 16);
        pwm_set_counter(pin.slice, plan.top);
        pwm_set_gpio_level(pin.step, plan.level);
        gpio_set_outover(pin.step, GPIO_OVERRIDE_NORMAL);
        gpio_put(pin.enable, false);
    }

    void start(Mask mask) override {
        hw_set_bits(&pwm_hw->en, slice_mask(mask));
    }

    void stop(Mask mask) override {
        // Freeze before forcing low so even a pulse that just rose meets minimum width.
        hw_clear_bits(&pwm_hw->en, slice_mask(mask));
        busy_wait_us_32(edge_guard_us);
        for (unsigned i = 0; i < pins.size(); ++i) {
            if (!(mask & (1u << i))) continue;
            gpio_set_outover(pins[i].step, GPIO_OVERRIDE_LOW);
            gpio_put(pins[i].enable, true);
        }
    }

    void set_direction(unsigned channel, bool direction) override {
        gpio_put(pins[channel].dir, direction);
    }

    uint64_t now_us() const override { return time_us_64(); }

private:
    static uint32_t slice_mask(Mask mask) {
        uint32_t result = 0;
        for (unsigned i = 0; i < pins.size(); ++i)
            if (mask & (1u << i)) result |= 1u << pins[i].slice;
        return result;
    }
};

class Transport {
public:
    explicit Transport(Controller& control) : control_(control) {}

    void disconnect() {
        if (connected_) control_.disconnected();
        connected_ = false;
        discard_input();
        begin_ = end_ = 0;
        tud_cdc_write_clear();
    }

    void poll() {
        if (!tud_cdc_connected()) {
            if (connected_) disconnect();
            return;
        }
        connected_ = true;
        send();
        if (control_.tick(false)) discard_input();
        // Limit command work between USB tasks and scheduler passes.
        for (unsigned budget = 0; budget < CFG_TUD_CDC_RX_BUFSIZE; ++budget) {
            const int value = tud_cdc_read_char();
            if (value < 0) break;
            auto line = reader_.push(static_cast<char>(value));
            if (!line.ready) continue;
            command(line);
            if (control_.tick(false)) discard_input();
        }
        if (control_.tick()) discard_input();
        send();
    }

private:
    void discard_input() {
        reader_.reset();
        tud_cdc_read_flush();
    }

    void send() {
        if (begin_ < end_) {
            begin_ += tud_cdc_write(tx_.data() + begin_, end_ - begin_);
            if (begin_ == end_) begin_ = end_ = 0;
        }
        tud_cdc_write_flush();
    }

    void enqueue(const char* text, int length, std::size_t capacity) {
        if (length < 0 || static_cast<std::size_t>(length) >= capacity ||
            static_cast<std::size_t>(length) > tx_.size() - (end_ - begin_)) {
            control_.record(Error::tx_overflow);
            return;
        }
        if (static_cast<std::size_t>(length) > tx_.size() - end_) {
            std::memmove(tx_.data(), tx_.data() + begin_, end_ - begin_);
            end_ -= begin_;
            begin_ = 0;
        }
        std::memcpy(tx_.data() + end_, text, length);
        end_ += length;
    }

    template<typename... Args>
    void reply(const char* format, Args... args) {
        char line[160];
        enqueue(line, std::snprintf(line, sizeof(line), format, args...), sizeof(line));
    }

    void status() {
        char line[768];
        int used = std::snprintf(line, sizeof(line),
            "OK STATUS {\"clock_hz\":%lu,\"last_stop\":\"%s\",\"last_error\":\"%s\",\"channels\":[",
            static_cast<unsigned long>(control_.clock_hz), stop_name(control_.last_stop),
            error_name(control_.error));
        for (unsigned i = 0; i < channel_count; ++i) {
            const auto& motor = control_.channels[i];
            const auto& pwm = motor.pwm;
            used += std::snprintf(line + used, sizeof(line) - used,
                "%s{\"channel\":%u,\"state\":\"%s\",\"direction\":%u,\"duration_ms\":%u,"
                "\"requested_hz\":%.9f,\"actual_hz\":%.9f,\"error_hz\":%.9f,"
                "\"div16\":%u,\"top\":%u}",
                i ? "," : "", i + 1, state_name(motor.state), static_cast<unsigned>(motor.direction),
                motor.duration_ms, pwm.requested, pwm.actual, pwm.actual - pwm.requested,
                pwm.div16, pwm.top);
        }
        used += std::snprintf(line + used, sizeof(line) - used, "]}\n");
        enqueue(line, used, sizeof(line));
    }

    void command(LineReader::Result line) {
        Command cmd;
        auto error = line.error;
        if (error == Error::none) error = parse(line.line, cmd);
        if (error == Error::none) error = control_.execute(cmd);
        if (error != Error::none) {
            control_.record(error);
            reply("ERR %s\n", error_name(error));
            return;
        }
        switch (cmd.op) {
        case Op::ping: reply("OK PONG Motor_Sound %u\n", protocol_version); break;
        case Op::version:
            reply("OK VERSION %s %u %u %u\n", firmware_version, protocol_version,
                  heartbeat_ms, timeout_ms);
            break;
        case Op::status: status(); break;
        case Op::heartbeat: reply("OK HEARTBEAT\n"); break;
        case Op::note: reply("OK NOTE\n"); break;
        case Op::freq: reply("OK FREQ\n"); break;
        case Op::sync: reply("OK SYNC\n"); break;
        case Op::dir: reply("OK DIR\n"); break;
        case Op::stop: reply("OK STOP\n"); break;
        case Op::caps:
            reply("OK CAPS %u %u %u %u %u %u %u %u %u\n", stream_version, channel_count,
                  stream_capacity, static_cast<unsigned>(min_hz * 1000),
                  static_cast<unsigned>(max_hz * 1000), max_duration_ms, stream_lead_ms,
                  stream_prefill_ms, stream_last_ms);
            break;
        case Op::bstat: {
            const auto info = control_.stream_status();
            reply("OK BSTAT %u %s %u %u %u\n", info.id, stream_name(info.state), info.position_ms,
                  info.horizon_ms, info.free);
            break;
        }
        case Op::begin: reply("OK BEGIN %u\n", control_.stream_status().id); break;
        case Op::add: reply("OK ADD\n"); break;
        case Op::advance: reply("OK ADV\n"); break;
        case Op::end: reply("OK END\n"); break;
        case Op::start: reply("OK START\n"); break;
        case Op::clear: reply("OK CLEAR\n"); break;
        }
    }

    Controller& control_;
    LineReader reader_;
    std::array<char, 2048> tx_{};
    std::size_t begin_{}, end_{};
    bool connected_{};
};

Transport* transport;
}

extern "C" void tud_suspend_cb(bool) { transport->disconnect(); }
extern "C" void tud_umount_cb() { transport->disconnect(); }
extern "C" void tud_cdc_line_state_cb(uint8_t, bool dtr, bool) {
    if (!dtr) transport->disconnect();
}

int main() {
    static PicoMotors motors;
    static Controller control(motors, clock_get_hz(clk_sys), watchdog_enable_caused_reboot(), get_rand_32());
    static Transport usb(control);
    transport = &usb;
    tusb_rhport_init_t config{TUSB_ROLE_DEVICE, TUSB_SPEED_FULL};
    if (!tusb_init(0, &config)) return 1;
    watchdog_enable(watchdog_ms, false);
    while (true) {
        tud_task_ext(0, false);
        usb.poll();
        watchdog_update();
    }
}
