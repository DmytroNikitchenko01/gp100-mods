#ifndef GP100_FLASH_LAYOUT_H
#define GP100_FLASH_LAYOUT_H

/* Offsets from the start of the 8 MiB FlexSPI device. */
#define GP100_USER_DATA_START     0x006c0000u

/* The stores use previously unused sectors of the factory-reset range.
 * Leave old preset and settings records available for read-only migration. */
#define GP100_PRESET_STORE_BASE   0x0078b000u
/* Slots P101 to P198 (P100 fits the last group of the first store), in the 480 KiB where Valeton's firmware keeps its factory
 * presets. OpenGP100 does not use those, and its installer does not write there; Valeton's own app does. */
#define GP100_PRESET_STORE2_BASE  0x00700000u
#define GP100_PRESET_ORDER_BASE   0x007e5000u
#define GP100_SETTINGS_STORE_BASE 0x007e7000u

#define GP100_RESET_PRESET_START   0x00778000u
#define GP100_RESET_PRESET_SECTORS 120u

#endif
