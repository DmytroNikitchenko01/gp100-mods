ENTRY(Reset_Handler)

HEAP_SIZE  = DEFINED(__heap_size__)  ? __heap_size__  : 0x1000;
STACK_SIZE = DEFINED(__stack_size__) ? __stack_size__ : 0x6000;   /* the deepest calls took 18.6 KB: a preset change with
                                                                  * GP100_PATCH_MAX_BLOCKS slots, plus the interrupts */
IMAGE_BASE = DEFINED(__stock_slot_build) ? 0x60081000 : 0x60000000;

MEMORY
{
    STOCK_ENTRY  (rx)  : ORIGIN = 0x60080020, LENGTH = 0x0fe0
    FLASH_CONFIG (rx)  : ORIGIN = IMAGE_BASE, LENGTH = 0x1000
    IVT          (rx)  : ORIGIN = IMAGE_BASE + 0x1000, LENGTH = 0x1000
    VECTORS      (rx)  : ORIGIN = IMAGE_BASE + 0x2000, LENGTH = 0x0400
    /* The first factory bank (rhythm PCM) begins at offset 0x133DDC. */
    FLASH        (rx)  : ORIGIN = IMAGE_BASE + 0x2400, LENGTH = 0x60133ddc - (IMAGE_BASE + 0x2400)
    ITCM         (rwx) : ORIGIN = 0x00000000, LENGTH = 0x00020000
    DTCM         (rwx) : ORIGIN = 0x20000000, LENGTH = 0x00020000
    OCRAM        (rwx) : ORIGIN = 0x20200000, LENGTH = 0x00040000
    SDRAM        (rwx) : ORIGIN = 0x80000000, LENGTH = 0x02000000
}

SECTIONS
{
    .stock_slot_entry :
    {
        KEEP(*(.stock_slot_entry))
    } > STOCK_ENTRY

    .flash_config :
    {
        __FLASH_BASE = .;
        KEEP(*(.boot_hdr.conf))
    } > FLASH_CONFIG

    .ivt :
    {
        KEEP(*(.boot_hdr.ivt))
        KEEP(*(.boot_hdr.boot_data))
        KEEP(*(.boot_hdr.dcd_data))
    } > IVT

    .isr_vector :
    {
        __VECTOR_TABLE = .;
        __Vectors = .;
        KEEP(*(.isr_vector))
        . = ALIGN(4);
    } > VECTORS

    /* The app looks for these strings in the update file to see what the firmware can do (src/gp100mods/features.py), so they
     * stay readable: ahead of the two compressed sections below. */
    .markers :
    {
        KEEP(*(.rodata.gp100_*_marker))
        . = ALIGN(4);
    } > FLASH

    /* The latency-sensitive audio code. It has no load image of its own: tools/pack_code.py compresses it together with
     * .sdram_code behind .packed_code, and BOARD_LoadCode puts both in their place at every start.
     * Match these objects ahead of the archive and flash catchalls below. */
    .ram_function :
    {
        . = ALIGN(32);
        __ram_function_start__ = .;
        *audio_binding.c.obj(.text .text.* .rodata .rodata.*)
        *audio_transport.c.obj(.text .text.* .rodata .rodata.*)
        *fsl_edma.c.obj(.text .text.* .rodata .rodata.*)
        *effect_processor.c.obj(.text .text.* .rodata .rodata.*)
        *cabinet.c.obj(.text .text.* .rodata .rodata.*)
        *cabinet_shape.c.obj(.text .text.* .rodata .rodata.*)
        *partitioned_convolution.c.obj(.text .text.* .rodata .rodata.*)
        *room_reverb.c.obj(.text .text.* .rodata .rodata.*)
        *audio_biquad.c.obj(.text .text.* .rodata .rodata.*)
        /* The clipping stages that amps and drives share. An amp runs its own code and one or two of these for every sample; from
         * the SDRAM they could land on the same lines of the I-cache and push each other out (JMP50 Jumped: 12 -> 22 units). */
        *clip_stage.c.obj(.text .text.* .rodata .rodata.*)
        *clean_stage.c.obj(.text .text.* .rodata .rodata.*)
        *clean_stage_split.c.obj(.text .text.* .rodata .rodata.*)
        *oversample_block.c.obj(.text .text.* .rodata .rodata.*)
        *nam_a2lite.c.obj(.text .text.*)
        *nam.c.obj(.text .text.*)
        *nam_rate.c.obj(.text .text.*)
        *audio_engine.c.obj(.text .text.* .rodata .rodata.*)
        *audio_output.c.obj(.text .text.* .rodata .rodata.*)
        *output_limiter.c.obj(.text .text.* .rodata .rodata.*)
        *audio_pcm.c.obj(.text .text.* .rodata .rodata.*)
        *audio_route.c.obj(.text .text.* .rodata .rodata.*)
        *audio_transition.c.obj(.text .text.* .rodata .rodata.*)
        *libm.a:*(.text .text.* .rodata .rodata.*)
        /* The USB interrupt has a higher priority than the audio interrupt, so an audio block waits for it: up to
         * 0.1 ms while this code ran from flash. Code only: the USB controller reads the descriptors itself. */
        *usb_device_ehci.c.obj(.text .text.*)
        *usb_device_dci.c.obj(.text .text.*)
        *usb_device_ch9.c.obj(.text .text.*)
        *usb_device_class.c.obj(.text .text.*)
        *usb_device_audio.c.obj(.text .text.*)
        *usb_device_adapter.c.obj(.text .text.*)
        *usb_audio_packet.c.obj(.text .text.*)
        *usb_audio_capture.c.obj(.text .text.*)
        *usb_audio_playback.c.obj(.text .text.*)
        *usb_audio_rate.c.obj(.text .text.*)
        *usb_device_state.c.obj(.text .text.*)
        *usb_midi_packet.c.obj(.text .text.*)
        /* Keep the ROM-call wrappers and their literals available while
         * FlexSPI is recovering from an erase, program, or cache reset. */
        *flash_storage.c.obj(.text .text.* .rodata .rodata.*)
        *fsl_romapi.c.obj(.text .text.* .rodata .rodata.*)
        *(CodeQuickAccess .ramfunc .ramfunc*)
        . = ALIGN(32);
        __ram_function_end__ = .;
    } > ITCM AT> ITCM

    /* Move the remaining reference code off the FlexSPI instruction path. In the flash it is compressed, see above. */
    .sdram_code :
    {
        __sdram_code_start__ = .;
        *libgp100_core.a:*(.text .text.* .rodata .rodata.*)
        . = ALIGN(32);
        __sdram_code_end__ = .;
    } > SDRAM AT> SDRAM

    .text :
    {
        . = ALIGN(4);
        *(.text .text*)
        *(.rodata .rodata*)
        *(.glue_7 .glue_7t)
        KEEP(*(.init))
        KEEP(*(.fini))
        . = ALIGN(4);
    } > FLASH

    .ARM.extab : { *(.ARM.extab* .gnu.linkonce.armextab.*) } > FLASH
    .ARM :
    {
        __exidx_start = .;
        *(.ARM.exidx*)
        __exidx_end = .;
    } > FLASH

    . = ALIGN(4);
    __etext = .;

    .data : AT(__etext)
    {
        . = ALIGN(4);
        __data_start__ = .;
        *(.data .data*)
        . = ALIGN(4);
        __data_end__ = .;
    } > DTCM

    __data_load_end__ = __etext + SIZEOF(.data);

    __noncache_load__ = __data_load_end__;

    /* BOARD_ConfigMPU maps OCRAM 0x20200000-0x2020FFFF as non-cacheable memory (DMA buffers). */
    .ncache.init : AT(__noncache_load__)
    {
        . = ALIGN(32);
        __noncachedata_start__ = .;
        *(NonCacheable.init)
        *(.noncache.init .noncache.init*)
        . = ALIGN(32);
        __noncachedata_init_end__ = .;
    } > OCRAM

    .ncache (NOLOAD) :
    {
        *(NonCacheable)
        *(.noncache .noncache*)
        . = ALIGN(32);
        __noncachedata_end__ = .;
    } > OCRAM

    /* gp100_packed_code_header_t (board/packed_code.h): the last bytes of the linked image. tools/pack_code.py fills in the two
     * zeros and appends the stream. */
    .packed_code ALIGN(__noncache_load__ + SIZEOF(.ncache.init), 4) : AT(ALIGN(__noncache_load__ + SIZEOF(.ncache.init), 4))
    {
        __packed_code__ = .;
        LONG(0x4b50474f)
        LONG(SIZEOF(.sdram_code))
        LONG(SIZEOF(.ram_function))
        LONG(0)
        LONG(0)
    } > FLASH

    /* BOARD_ConfigMPU makes OCRAM from 0x20210000 up cacheable (write-back, write-allocate): the NAM network
     * (audio/effects/nam/nam.c) reads and writes about 116 KB here in every audio block. Nothing the DMA
     * controllers touch may go here. */
    .ocram_cached 0x20210000 (NOLOAD) :
    {
        __ocram_cached_start__ = .;
        *(.ocram_cached .ocram_cached*)
        . = ALIGN(32);
        __ocram_cached_end__ = .;
    } > OCRAM

    .bss (NOLOAD) :
    {
        . = ALIGN(8);
        __bss_start__ = .;
        *(.bss.qh_buffer)   /* USB: on a 2 KB boundary, as .bss itself then is. Anywhere else it leaves a hole of up to 2 KB */
        *(.bss .bss*)
        *(COMMON)
        . = ALIGN(8);
        __bss_end__ = .;
    } > DTCM

    /* SEMC is established by the boot-ROM DCD before Reset_Handler. These
     * sections are NOLOAD so the XIP image does not contain 32 MiB of padding;
     * main clears only .sdram_bss after its destructive-safe probe succeeds. */
    .sdram_bss (NOLOAD) :
    {
        . = ALIGN(32);
        __sdram_bss_start__ = .;
        KEEP(*(.sdram_bss .sdram_bss*))
        . = ALIGN(32);
        __sdram_bss_end__ = .;
    } > SDRAM

    .sdram_noinit (NOLOAD) :
    {
        . = ALIGN(32);
        __sdram_noinit_start__ = .;
        KEEP(*(.sdram_noinit .sdram_noinit*))
        . = ALIGN(32);
        __effect_state_start__ = .;
        . += 0x00e00000; /* GP100_PATCH_DSP_POOL */
        __effect_state_end__ = .;
        __sdram_noinit_end__ = .;
    } > SDRAM

    .heap (NOLOAD) :
    {
        . = ALIGN(8);
        __HeapBase = .;
        . += HEAP_SIZE;
        __HeapLimit = .;
        end = .;
    } > DTCM

    .stack (NOLOAD) :
    {
        . = ALIGN(8);
        . += STACK_SIZE;
        __StackLimit = . - STACK_SIZE;
        __StackTop = .;
    } > DTCM

    ASSERT(__StackTop <= ORIGIN(DTCM) + LENGTH(DTCM), "DTCM overflow")
    ASSERT(__noncachedata_end__ <= 0x20210000, "non-cacheable OCRAM must stay below 0x20210000 (BOARD_ConfigMPU)")
    ASSERT(__ocram_cached_end__ <= ORIGIN(OCRAM) + LENGTH(OCRAM), "OCRAM overflow")
    ASSERT(__sdram_noinit_end__ <= ORIGIN(SDRAM) + LENGTH(SDRAM), "SDRAM overflow")
    ASSERT(SIZEOF(.flash_config) == 0x200, "FCB must be exactly 512 bytes")
    ASSERT(SIZEOF(.isr_vector) <= LENGTH(VECTORS), "vector table overflow")
    ASSERT(__sdram_code_end__ == __sdram_bss_start__ && SIZEOF(.ram_function) <= SIZEOF(.sdram_bss),
           "BOARD_LoadCode unpacks the ITCM code into the start of .sdram_bss")
    ASSERT(__ocram_cached_start__ + 0x2000 <= ORIGIN(OCRAM) + LENGTH(OCRAM), "no work memory for BOARD_LoadCode")
    /* Whether the compressed code still ends before the factory audio is checked by tools/pack_code.py. */
}
