#ifndef GP100_STOCK_RECOVERY_H
#define GP100_STOCK_RECOVERY_H

#define GP100_STOCK_RECOVERY_HEADER 0x60020000
#define GP100_STOCK_BOOT_IMAGE 0x60003479
#define GP100_STOCK_LOADER_CRC_SIZE 0xacu
#define GP100_STOCK_RECOVERY_CRC_SIZE 0x195a2u

#ifndef __ASSEMBLER__
#include "storage/device_identity.h"

#include <stdbool.h>

bool GP100_StockRecoveryAvailable(void);
bool GP100_StockRecoveryReadDeviceRecord(uint8_t record[GP100_DEVICE_RECORD_SIZE]);
void GP100_StockRecoveryEnter(void);
void GP100_ResetAfterUserRestore(void);
#endif

#endif
