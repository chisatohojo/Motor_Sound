#pragma once

#include "control.hpp"

namespace motor_sound {
inline constexpr std::size_t response_buffer_size = 768;
int handle_line(Controller& control, LineReader::Result line, char* buffer, std::size_t capacity);
}
