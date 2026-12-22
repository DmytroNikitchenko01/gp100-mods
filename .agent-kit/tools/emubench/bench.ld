ENTRY(Reset_Handler)
MEMORY { RAM (rwx) : ORIGIN = 0x80000000, LENGTH = 0x01000000 }
SECTIONS {
  .vectors : { KEEP(*(.vectors)) } > RAM
  .text : { *(.text .text.* .ramfunc .ramfunc.*) *(.rodata .rodata.*) } > RAM
  .ARM.exidx : { *(.ARM.exidx*) } > RAM
  .data : { __data_start = .; *(.data .data.*) __data_end = .; } > RAM
  .bss (NOLOAD) : { . = ALIGN(8); __bss_start = .; *(.bss .bss.* COMMON .sdram_bss* .ocram_cached*) . = ALIGN(8); __bss_end = .; } > RAM
  __stack_top = ORIGIN(RAM) + LENGTH(RAM);
}
