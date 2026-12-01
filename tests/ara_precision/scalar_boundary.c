/* Functional check: scalar code can use the shared CSR boundary on vector hardware. */
#include "cva6_profile.h"

__attribute__((section(".tohost"), aligned(64))) volatile uint64_t tohost = 0;
__attribute__((section(".tohost"), aligned(64))) volatile uint64_t fromhost = 0;

int main(void)
{
    const uint64_t begin = cp_ara_cycle();
    __asm__ volatile("nop" ::: "memory");
    const uint64_t end = cp_ara_cycle();
    return end <= begin;
}
