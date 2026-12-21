#include <stdint.h>
extern int main(void);
extern uint32_t __stack_top, __bss_start, __bss_end, __data_start, __data_end, __data_load;
void Reset_Handler(void)
{
    volatile uint32_t *cpacr = (volatile uint32_t *)0xE000ED88u;
    *cpacr |= 0xFu << 20;
    __asm volatile("dsb\n isb");
    for (uint32_t *p = &__bss_start; p < &__bss_end; ++p) *p = 0;
    main();
    for (;;) {}
}
__attribute__((section(".vectors"), used)) const void *vectors[2] = { &__stack_top, (void *)Reset_Handler };
void *_sbrk(int incr) { (void)incr; return (void *)-1; }
