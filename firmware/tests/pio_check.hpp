#pragma once

#include "vcm.pio.h"
#include <vector>

// Execute SDK-assembled PIO v1 opcodes, with an empty TX FIFO and no CPU service.
// Model only instructions used by this SM, rejecting any wait, pull or unknown opcode.
struct Trace {
    unsigned pc{}, pins{4};
    uint32_t x{}, y{}, osr{}, isr{}, rx[4]{};
    std::vector<unsigned> samples;
    void run() {
        while (pc != vcm_shot_offset_park) {
            CHECK(pc <= vcm_shot_wrap && samples.size() < 40100);
            const unsigned op = vcm_shot_program_instructions[pc++];
            const unsigned arg = op & 31, field = (op >> 5) & 7;
            switch (op >> 13) {
            case 0:
                CHECK(field == 0 || field == 2 || field == 4);
                if (!field || (field == 2 ? x-- : y--)) pc = arg;
                break;
            case 3: {
                CHECK(arg > 0);
                const auto bits = osr & ((1u << arg) - 1);
                osr >>= arg;
                if (field == 0) pins = bits;
                else if (field == 1) x = bits;
                else if (field == 2) y = bits;
                else CHECK(field == 3);
                break;
            }
            case 4:
                CHECK(op == 0x8090 || op == 0x8098);
                osr = rx[op == 0x8090 ? y & 3 : 0];
                break;
            case 5:
                if (op == 0xa0c2) isr = y;
                else if (op == 0xa046) y = isr;
                else CHECK((op & 0xe0ff) == 0xa042); // NOP
                break;
            case 7:
                CHECK(field == 0);
                pins = arg;
                break;
            default: CHECK(false);
            }
            CHECK(pins == 0 || pins == 4 || pins == 5 || pins == 6);
            samples.insert(samples.end(), 1 + ((op >> 8) & 31), pins);
        }
        CHECK(!pins && vcm_shot_program_instructions[pc] == 0);
    }
};

inline void check_program() {
    for (unsigned ms = 1; ms <= 5; ++ms) for (bool reverse : {false, true}) {
        Trace sm;
        sm.pc = vcm_shot_offset_shot;
        sm.rx[0] = Vcm::shot_word(reverse, ms * 1000);
        sm.run();
        CHECK(sm.samples.size() == 2 + 2000 * ms + 2);
        for (unsigned i = 2; i < 2 + 2000 * ms; ++i) CHECK(sm.samples[i] == (reverse ? 6u : 5u));
    }
    for (unsigned hz : {250u, 262u, 440u, 500u, 880u, 1000u}) {
        for (unsigned duty : {10u, 11u, 20u, 49u, 50u}) for (unsigned n = 1; n <= 8; ++n) {
            const Burst b{hz, duty, n, (1000000u + hz / 2) / hz};
            if (b.duration_us() > 20000 || b.on_us() > 5000) continue;
            Trace sm;
            sm.pc = vcm_shot_offset_burst;
            sm.y = b.half_count_minus_one();
            for (unsigned i = 0; i < 4; ++i) sm.rx[i] = b.word(i);
            sm.run();
            CHECK(sm.samples.size() == 7 + b.duration_us() * 2 + 2);
            unsigned forward = 0, reverse = 0;
            for (unsigned t = 0; t < b.duration_us() * 2; ++t) {
                const unsigned phase = t % b.half_ticks;
                const bool active = phase / 100 < b.carriers() && phase % 100 < duty;
                const unsigned pins = sm.samples[t + 7];
                CHECK(pins == (active ? (t / b.half_ticks % 2 ? 6u : 5u) : 4u));
                if (phase + 100 >= b.half_ticks) CHECK(pins == 4);
                forward += pins == 5;
                reverse += pins == 6;
            }
            CHECK(forward == reverse && forward == b.on_us());
        }
    }
}
