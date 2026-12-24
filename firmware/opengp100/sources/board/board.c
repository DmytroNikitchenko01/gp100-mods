#include "board.h"

#include "fsl_clock.h"
#include "packed_code.h"
#include "peripherals.h"
#include "stock_recovery.h"
#include "storage/flash_update.h"
#include "storage/preset_record.h"

#include <string.h>

volatile gp100_board_state_t g_gp100_board_state;

#if defined(GP100_STOCK_SLOT_BUILD)
static bool StockRecoveryKnown(uint32_t loaderCrc, uint32_t recoveryCrc)
{
    return loaderCrc == UINT32_C(0xccc799ed) && recoveryCrc == UINT32_C(0xd3e19b6f);
}
#endif

bool GP100_StockRecoveryAvailable(void)
{
#if defined(GP100_STOCK_SLOT_BUILD)
    const uint8_t *loader = (const uint8_t *)(GP100_STOCK_BOOT_IMAGE & ~1u);
    const uint8_t *recovery = (const uint8_t *)GP100_STOCK_RECOVERY_HEADER;

    /* The entry point is specific to the stock loader in the GP-100 dump. */
    return StockRecoveryKnown(gp100_crc32(loader, GP100_STOCK_LOADER_CRC_SIZE),
                              gp100_crc32(recovery, GP100_STOCK_RECOVERY_CRC_SIZE));
#else
    return false;
#endif
}

bool GP100_StockRecoveryReadDeviceRecord(uint8_t record[GP100_DEVICE_RECORD_SIZE])
{
#if defined(GP100_STOCK_SLOT_BUILD)
    const uint8_t *source =
        (const uint8_t *)(uintptr_t)(0x60000000u + GP100_DEVICE_RECORD_FLASH_OFFSET);

    for (size_t i = GP100_DEVICE_ID_SIZE; i < GP100_DEVICE_RECORD_SIZE; ++i)
    {
        /* The recovery writer carries the substitution table as MIDI data bytes. */
        if (source[i] > 0x7fu)
        {
            return false;
        }
    }
    for (size_t i = GP100_DEVICE_RECORD_SIZE; i < GP100_FLASH_SECTOR_SIZE; ++i)
    {
        /* The recovery loader erases the whole sector before programming the app. */
        if (source[i] != 0xffu)
        {
            return false;
        }
    }
    memcpy(record, source, GP100_DEVICE_RECORD_SIZE);
    return true;
#else
    (void)record;
    return false;
#endif
}

void GP100_StockRecoveryEnter(void)
{
#if defined(GP100_STOCK_SLOT_BUILD)
    extern void GP100_StockRecoveryJump(void) __attribute__((noreturn));

    __disable_irq();
    SysTick->CTRL = 0u;
    SCB->ICSR = SCB_ICSR_PENDSTCLR_Msk | SCB_ICSR_PENDSVCLR_Msk;
    for (size_t word = 0u; word < sizeof(NVIC->ICER) / sizeof(NVIC->ICER[0]); ++word)
    {
        NVIC->ICER[word] = UINT32_MAX;
        NVIC->ICPR[word] = UINT32_MAX;
    }
    SCB_DisableDCache();
    SCB_DisableICache();
    ARM_MPU_Disable();
    GP100_StockRecoveryJump();
#endif
}

void GP100_ResetAfterUserRestore(void)
{
#if defined(GP100_STOCK_SLOT_BUILD)
    extern void GP100_StockSlotSystemReset(void) __attribute__((noreturn));

    __disable_irq();
    SCB_DisableDCache();
    SCB_DisableICache();
    GP100_StockSlotSystemReset();
#else
    NVIC_SystemReset();
#endif
}

extern uint8_t __sdram_code_start__[];
extern uint8_t __sdram_code_end__[];
extern uint8_t __ram_function_start__[];
extern uint8_t __ocram_cached_start__[];
extern const gp100_packed_code_header_t __packed_code__;
extern uint8_t __sdram_bss_start__[];
extern uint8_t __sdram_bss_end__[];

#if defined(GP100_AUTOSTART_AUDIO)
static bool BOARD_WaitForClockFlag(volatile const uint32_t *reg, uint32_t mask)
{
    for (uint32_t count = 0u; count < 1000000u; ++count)
    {
        if ((*reg & mask) != 0u)
        {
            return true;
        }
    }
    return false;
}

static bool BOARD_InitAudioClockRoots(void)
{
    /* Keep the ROM's independent SEMC root and the active FlexSPI clock.
     * The factory bootloader runs the Cortex-M7 at 600 MHz with IPG at 150 MHz. */
    if ((CCM->CBCDR & CCM_CBCDR_SEMC_CLK_SEL_MASK) == 0u)
    {
        return false;
    }
    if (CLOCK_GetFreq(kCLOCK_CpuClk) != 600000000u)
    {
        DCDC->REG3 = (DCDC->REG3 & ~DCDC_REG3_TRG_MASK) | DCDC_REG3_TRG(0x12u);
        if (!BOARD_WaitForClockFlag(&DCDC->REG0, DCDC_REG0_STS_DC_OK_MASK))
        {
            return false;
        }
        /* Use the oscillator for PERIPH while changing its PLL source. */
        CLOCK_SetMux(kCLOCK_PeriphClk2Mux, 1u);
        CLOCK_SetMux(kCLOCK_PeriphMux, 1u);
        CLOCK_SetDiv(kCLOCK_IpgDiv, kCLOCK_IpgDivBy4);
        CLOCK_SetDiv(kCLOCK_ArmDiv, 1u);
        CCM_ANALOG->PLL_ARM = CCM_ANALOG_PLL_ARM_ENABLE_MASK |
                             CCM_ANALOG_PLL_ARM_DIV_SELECT(100u);
        if (!BOARD_WaitForClockFlag(&CCM_ANALOG->PLL_ARM,
                                    CCM_ANALOG_PLL_ARM_LOCK_MASK))
        {
            return false;
        }
        CLOCK_SetMux(kCLOCK_PrePeriphMux, 3u);
        CLOCK_SetMux(kCLOCK_PeriphMux, 0u);
        CLOCK_SetDiv(kCLOCK_AhbDiv, kCLOCK_AhbDivBy1);
    }

    /* V2.1.0 audio_init at 0x3c90 selects PLL4 / 64 for the SAI1 root.
     * SAI still receives BCLK, frame sync and MCLK from the board. */
    CCM_ANALOG->PLL_AUDIO_NUM = CCM_ANALOG_PLL_AUDIO_NUM_A(77u);
    CCM_ANALOG->PLL_AUDIO_DENOM = CCM_ANALOG_PLL_AUDIO_DENOM_B(100u);
    CCM_ANALOG->MISC2 &= ~(CCM_ANALOG_MISC2_AUDIO_DIV_LSB_MASK |
                          CCM_ANALOG_MISC2_AUDIO_DIV_MSB_MASK);
    CCM_ANALOG->PLL_AUDIO = CCM_ANALOG_PLL_AUDIO_ENABLE_MASK |
                           CCM_ANALOG_PLL_AUDIO_DIV_SELECT(32u) |
                           CCM_ANALOG_PLL_AUDIO_POST_DIV_SELECT(2u);
    if (!BOARD_WaitForClockFlag(&CCM_ANALOG->PLL_AUDIO,
                                CCM_ANALOG_PLL_AUDIO_LOCK_MASK))
    {
        return false;
    }
    CLOCK_SetMux(kCLOCK_Sai1Mux, 2u);
    CLOCK_SetDiv(kCLOCK_Sai1PreDiv, kCLOCK_Sai1PreDivBy1);
    CLOCK_SetDiv(kCLOCK_Sai1Div, 63u);
    return true;
}
#endif

void BOARD_ConfigMPU(void)
{
    if ((SCB->CCR & SCB_CCR_IC_Msk) != 0u)
    {
        SCB_DisableICache();
    }
    if ((SCB->CCR & SCB_CCR_DC_Msk) != 0u)
    {
        SCB_DisableDCache();
    }

    ARM_MPU_Disable();

    /* Deny speculative access first, then open only the regions this board uses. */
    MPU->RBAR = ARM_MPU_RBAR(0, 0x00000000u);
    MPU->RASR = ARM_MPU_RASR(1, ARM_MPU_AP_NONE, 0, 0, 0, 0, 0, ARM_MPU_REGION_SIZE_4GB);

    MPU->RBAR = ARM_MPU_RBAR(1, 0x00000000u);
    MPU->RASR = ARM_MPU_RASR(0, ARM_MPU_AP_FULL, 0, 0, 1, 1, 0, ARM_MPU_REGION_SIZE_128KB);

    MPU->RBAR = ARM_MPU_RBAR(2, 0x20000000u);
    MPU->RASR = ARM_MPU_RASR(0, ARM_MPU_AP_FULL, 0, 0, 1, 1, 0, ARM_MPU_REGION_SIZE_128KB);

    /* The linker puts .ncache and .ncache.init in the first 64 KiB of OCRAM. CPU
     * reads and writes there must see the same storage as the DMA controllers. */
    MPU->RBAR = ARM_MPU_RBAR(3, 0x20200000u);
    MPU->RASR = ARM_MPU_RASR(1, ARM_MPU_AP_FULL, 1, 1, 0, 0, 0, ARM_MPU_REGION_SIZE_256KB);

    MPU->RBAR = ARM_MPU_RBAR(4, 0x40000000u);
    MPU->RASR = ARM_MPU_RASR(1, ARM_MPU_AP_FULL, 2, 0, 0, 0, 0, ARM_MPU_REGION_SIZE_4MB);

    MPU->RBAR = ARM_MPU_RBAR(5, 0x60000000u);
    MPU->RASR = ARM_MPU_RASR(0, ARM_MPU_AP_RO, 0, 0, 1, 1, 0, ARM_MPU_REGION_SIZE_8MB);

    MPU->RBAR = ARM_MPU_RBAR(6, BOARD_SDRAM_BASE);
    MPU->RASR = ARM_MPU_RASR(0, ARM_MPU_AP_FULL, 0, 0, 1, 1, 0, ARM_MPU_REGION_SIZE_32MB);

    /* The FlexSPI driver reads its API table and runs code in the 96 KiB
     * on-chip ROM. Disable the last two 16 KiB subregions above the ROM. */
    MPU->RBAR = ARM_MPU_RBAR(7, 0x00200000u);
    MPU->RASR = ARM_MPU_RASR(0, ARM_MPU_AP_RO, 0, 0, 1, 0, 0xc0u,
                            ARM_MPU_REGION_SIZE_128KB);

    /* OCRAM above the first 64 KiB (subregions 0 and 1 of 32 KiB stay with region 3, non-cacheable) is
     * normal write-back, write-allocate memory for CPU-only data: the linker's .ocram_cached (NAM network). */
    MPU->RBAR = ARM_MPU_RBAR(8, 0x20200000u);
    MPU->RASR = ARM_MPU_RASR(1, ARM_MPU_AP_FULL, 1, 0, 1, 1, 0x03u, ARM_MPU_REGION_SIZE_256KB);

    ARM_MPU_Enable(MPU_CTRL_PRIVDEFENA_Msk);
    SCB_EnableDCache();
    SCB_EnableICache();
}

void BOARD_InitBootClocks(void)
{
    /* Keep the DCD clock roots. Leave the system in Run mode when the core
     * idles so SysTick and the peripheral clocks can wake the application. */
    CLOCK_SetMode(kCLOCK_ModeRun);
    CLOCK_SetXtalFreq(BOARD_XTAL0_CLK_HZ);
    CLOCK_SetRtcXtalFreq(BOARD_XTAL32K_CLK_HZ);
#if defined(GP100_AUTOSTART_AUDIO)
    if (!BOARD_InitAudioClockRoots())
    {
        g_gp100_board_state.peripheral_errors |= kGP100_ErrorAudioClock;
    }
#endif
    SystemCoreClockUpdate();

    g_gp100_board_state.core_clock_hz = CLOCK_GetFreq(kCLOCK_CpuClk);
    g_gp100_board_state.ahb_clock_hz = CLOCK_GetFreq(kCLOCK_AhbClk);
    g_gp100_board_state.ipg_clock_hz = CLOCK_GetFreq(kCLOCK_IpgClk);
    g_gp100_board_state.semc_clock_hz = CLOCK_GetFreq(kCLOCK_SemcClk);
    g_gp100_board_state.sai1_clock_hz = CLOCK_GetClockRootFreq(kCLOCK_Sai1ClkRoot);
    g_gp100_board_state.lpspi_clock_hz = CLOCK_GetClockRootFreq(kCLOCK_LpspiClkRoot);
    g_gp100_board_state.initialized |= kGP100_InitClocks;
}

bool BOARD_TestSdram(void)
{
    static const uint32_t patterns[] = {
        0x00000000u, 0xffffffffu, 0xaaaaaaaaU, 0x55555555u, 0xa5a55a5au,
    };
    volatile uint32_t *const probes[] = {
        (volatile uint32_t *)(BOARD_SDRAM_BASE + 0x00000000u),
        (volatile uint32_t *)(BOARD_SDRAM_BASE + 0x00001000u),
        (volatile uint32_t *)(BOARD_SDRAM_BASE + 0x01000000u),
        (volatile uint32_t *)(BOARD_SDRAM_BASE + BOARD_SDRAM_SIZE - 4u),
    };
    uint32_t saved[sizeof(probes) / sizeof(probes[0])];

    for (uint32_t i = 0; i < (uint32_t)(sizeof(probes) / sizeof(probes[0])); ++i)
    {
        saved[i] = *probes[i];
    }

    bool ok = true;
    for (uint32_t p = 0; p < (uint32_t)(sizeof(patterns) / sizeof(patterns[0])); ++p)
    {
        for (uint32_t i = 0; i < (uint32_t)(sizeof(probes) / sizeof(probes[0])); ++i)
        {
            *probes[i] = patterns[p] ^ (uint32_t)(uintptr_t)probes[i];
        }
        __DSB();
        SCB_CleanInvalidateDCache();
        for (uint32_t i = 0; i < (uint32_t)(sizeof(probes) / sizeof(probes[0])); ++i)
        {
            if (*probes[i] != (patterns[p] ^ (uint32_t)(uintptr_t)probes[i]))
            {
                ok = false;
            }
        }
    }

    for (uint32_t i = 0; i < (uint32_t)(sizeof(probes) / sizeof(probes[0])); ++i)
    {
        *probes[i] = saved[i];
    }
    __DSB();
    SCB_CleanDCache();

    if (ok)
    {
        g_gp100_board_state.initialized |= kGP100_InitSdramTested;
    }
    return ok;
}

bool BOARD_LoadCode(void)
{
    const gp100_packed_code_header_t *const header = &__packed_code__;
    /* The ITCM code comes out behind the SDRAM code, in the variables that BOARD_InitSdramSections clears next. The work memory
     * is NAM's, which nothing uses yet. */
    uint8_t *const code = __sdram_code_start__;
    const size_t sdramSize = (uintptr_t)__sdram_code_end__ - (uintptr_t)__sdram_code_start__;
    const size_t capacity = (uintptr_t)__sdram_bss_end__ - (uintptr_t)__sdram_code_start__;
    gp100_packed_code_work_t *const work = (gp100_packed_code_work_t *)(void *)__ocram_cached_start__;
    bool ok = false;

    for (uint32_t attempt = 0u; attempt < 2u && !ok; ++attempt)
    {
        /* The second time read the flash itself, not what the cache holds of it. */
        SCB_CleanInvalidateDCache();
        ok = header->sdram_size == sdramSize && gp100_packed_code_unpack(header, code, capacity, work);
    }
    if (!ok)
    {
        return false;
    }
    gp100_packed_code_copy((uint32_t *)(void *)__ram_function_start__, (const uint32_t *)(void *)(code + sdramSize), header->itcm_size);
    SCB_CleanDCache_by_Addr((uint32_t *)(void *)code, (int32_t)sdramSize);
    SCB_InvalidateICache();
    __DSB();
    __ISB();
    return true;
}

void BOARD_RecoverWithoutCode(void)
{
#if defined(GP100_STOCK_SLOT_BUILD)
    /* As GP100_StockRecoveryAvailable, with a CRC that runs from flash: gp100_crc32 is part of the code that is missing. */
    uint32_t *const table = ((gp100_packed_code_work_t *)(void *)__ocram_cached_start__)->crc_table;

    if (StockRecoveryKnown(
            gp100_packed_code_crc32((const uint8_t *)(GP100_STOCK_BOOT_IMAGE & ~1u), GP100_STOCK_LOADER_CRC_SIZE, table),
            gp100_packed_code_crc32((const uint8_t *)GP100_STOCK_RECOVERY_HEADER, GP100_STOCK_RECOVERY_CRC_SIZE, table)))
    {
        GP100_StockRecoveryEnter();
    }
#endif
    /* An unknown bootloader: stop. Both footswitches and PARA at power-on start its recovery without this firmware. */
    __disable_irq();
    for (;;)
    {
        __NOP();
    }
}

void BOARD_InitSdramSections(void)
{
    uint8_t *cursor = __sdram_bss_start__;

    while (cursor < __sdram_bss_end__)
    {
        *cursor++ = 0u;
    }
    __DSB();
}
