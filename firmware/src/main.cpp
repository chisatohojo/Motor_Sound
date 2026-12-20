#include "protocol.hpp"

#include "hardware/clocks.h"
#include "hardware/pwm.h"
#include "hardware/pio.h"
#include "vcm.pio.h"
#include "hardware/watchdog.h"
#include "pico/rand.h"
#include "pico/stdlib.h"
#include "tusb.h"

#include <algorithm>
#include <cstring>

using namespace motor_sound;

namespace {
constexpr auto& pins = motor_pins;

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
        output(h1_sleep, false);
        output(h1_ain1, false);
        output(h1_ain2, false);
        sm_ = pio_claim_unused_sm(pio0, true);
        offset_ = pio_add_program(pio0, &vcm_shot_program);
        auto config = vcm_shot_program_get_default_config(offset_);
        sm_config_set_set_pins(&config, h1_ain1, 3);
        sm_config_set_out_pins(&config, h1_ain1, 3);
        sm_config_set_out_shift(&config, true, false, 32);
        sm_config_set_clkdiv(&config, clock_get_hz(clk_sys) / 2000000.0f);
        pio_sm_init(pio0, sm_, offset_, &config);
        pio_sm_set_pins_with_mask(pio0, sm_, 0, 7u << h1_ain1);
        pio_sm_set_consecutive_pindirs(pio0, sm_, h1_ain1, 3, true);
        for (unsigned pin = h1_ain1; pin <= h1_sleep; ++pin) pio_gpio_init(pio0, pin);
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
        for (unsigned i = 0; i < channel_count; ++i) {
            if (!(mask & (1u << i))) continue;
            gpio_set_outover(pins[i].step, GPIO_OVERRIDE_LOW);
            gpio_put(pins[i].enable, true);
        }
    }

    void set_direction(unsigned channel, bool direction) override {
        gpio_put(pins[channel].dir, direction);
    }

    uint64_t now_us() const override { return time_us_64(); }

    void sleep_bridge() override {
        // Mask the physical bridge before halting the SM. A stalled CPU between
        // disable and SET must not freeze a HIGH pin on the driver.
        gpio_set_outover(h1_sleep, GPIO_OVERRIDE_LOW);
        gpio_set_outover(h1_ain1, GPIO_OVERRIDE_LOW);
        gpio_set_outover(h1_ain2, GPIO_OVERRIDE_LOW);
        pio_sm_set_enabled(pio0, sm_, false);
        pio_sm_restart(pio0, sm_);
        pio_sm_exec(pio0, sm_, pio_encode_set(pio_pins, 0));
        // TX is never used. Erase every random-access RX configuration slot.
        for (unsigned i = 0; i < 4; ++i) pio0->rxf_putget[sm_][i] = 0;
        pio_sm_exec(pio0, sm_, pio_encode_jmp(offset_));
    }

    void wake_bridge() override {
        // The parked SM has already cleared all three pins.
        gpio_set_outover(h1_ain1, GPIO_OVERRIDE_NORMAL);
        gpio_set_outover(h1_ain2, GPIO_OVERRIDE_NORMAL);
        gpio_set_outover(h1_sleep, GPIO_OVERRIDE_NORMAL);
        pio_sm_exec(pio0, sm_, pio_encode_set(pio_pins, 4));
    }

    void one_shot(bool reverse, unsigned width_us) override {
        pio0->rxf_putget[sm_][0] = Vcm::shot_word(reverse, width_us);
        pio_sm_exec(pio0, sm_, pio_encode_jmp(offset_ + vcm_shot_offset_shot));
        pio_sm_set_enabled(pio0, sm_, true);
    }

    void burst(const Burst& plan) override {
        for (unsigned i = 0; i < 4; ++i) pio0->rxf_putget[sm_][i] = plan.word(i);
        pio_sm_exec(pio0, sm_, pio_encode_set(pio_y, plan.half_count_minus_one()));
        pio_sm_exec(pio0, sm_, pio_encode_jmp(offset_ + vcm_shot_offset_burst));
        pio_sm_set_enabled(pio0, sm_, true);
    }

    bool pulse_finished() const override {
        return pio_sm_get_pc(pio0, sm_) == offset_ + vcm_shot_offset_park;
    }

private:
    unsigned sm_{}, offset_{};
    static uint32_t slice_mask(Mask mask) {
        uint32_t result = 0;
        for (unsigned i = 0; i < channel_count; ++i)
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
        control_.timing.rx_peak = std::max(control_.timing.rx_peak, static_cast<unsigned>(tud_cdc_available()));
        // Give TinyUSB and the safety tick a turn after every complete command.
        for (unsigned budget = 0; budget < CFG_TUD_CDC_RX_BUFSIZE; ++budget) {
            const int value = tud_cdc_read_char();
            if (value < 0) break;
            auto line = reader_.push(static_cast<char>(value));
            if (!line.ready) continue;
            command(line);
            if (control_.tick(false)) discard_input();
            break;
        }
        // An already queued STOP must be processed before starting another note.
        const bool pending = reader_.pending_stop() || (control_.h1.active() && reader_.partial());
        if (control_.tick(tud_cdc_available() == 0 && !pending)) discard_input();
        send();
    }

private:
    void discard_input() {
        reader_.reset();
        tud_cdc_read_flush();
    }

    void send() {
        if (begin_ < end_) {
            const auto written = tud_cdc_write(tx_.data() + begin_, end_ - begin_);
            if (written == 0) ++control_.timing.tx_stalls;
            begin_ += written;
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
        control_.timing.tx_peak = std::max(control_.timing.tx_peak, static_cast<unsigned>(end_ - begin_));
    }

    void command(LineReader::Result line) {
        char response[response_buffer_size];
        enqueue(response, handle_line(control_, line, response, sizeof(response)), sizeof(response));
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
