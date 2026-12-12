#include "pico/unique_id.h"
#include "tusb.h"

// Use the Raspberry Pi SDK CDC identity for this Pico 2 prototype.
static const tusb_desc_device_t device = {
    .bLength = sizeof(tusb_desc_device_t),
    .bDescriptorType = TUSB_DESC_DEVICE,
    .bcdUSB = 0x0200,
    .bDeviceClass = TUSB_CLASS_MISC,
    .bDeviceSubClass = MISC_SUBCLASS_COMMON,
    .bDeviceProtocol = MISC_PROTOCOL_IAD,
    .bMaxPacketSize0 = CFG_TUD_ENDPOINT0_SIZE,
    .idVendor = 0x2e8a,
    .idProduct = 0x0009,
    .bcdDevice = 0x0100,
    .iProduct = 1,
    .iSerialNumber = 2,
    .bNumConfigurations = 1,
};

enum { config_size = TUD_CONFIG_DESC_LEN + TUD_CDC_DESC_LEN };
static const uint8_t config[] = {
    TUD_CONFIG_DESCRIPTOR(1, 2, 0, config_size, 0, 250),
    TUD_CDC_DESCRIPTOR(0, 1, 0x81, 8, 0x02, 0x82, 64),
};

const uint8_t* tud_descriptor_device_cb(void) {
    return (const uint8_t*)&device;
}

const uint8_t* tud_descriptor_configuration_cb(uint8_t index) {
    return index == 0 ? config : NULL;
}

const uint16_t* tud_descriptor_string_cb(uint8_t index, uint16_t langid) {
    (void)langid;
    static uint16_t descriptor[32];
    const char* string = "Motor_Sound";
    char serial[2 * PICO_UNIQUE_BOARD_ID_SIZE_BYTES + 1];
    unsigned length = 0;
    if (index == 0) {
        descriptor[++length] = 0x0409;
    } else if (index == 1 || index == 2) {
        if (index == 2) {
            pico_get_unique_board_id_string(serial, sizeof(serial));
            string = serial;
        }
        for (; string[length]; ++length) descriptor[length + 1] = (uint8_t)string[length];
    } else {
        return NULL;
    }
    descriptor[0] = (TUSB_DESC_STRING << 8) | (2 * length + 2);
    return descriptor;
}
