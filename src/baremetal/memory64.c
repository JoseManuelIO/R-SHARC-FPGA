/* Scalar RV64GC memcpy/memset recovered from R-SHARC, 2026-11-30.
 * Origin: baremetal/cartpole/first_step_pair/memory_candidate.c
 * Original SHA256: 08129d8ac071f0d8c0c42aac7470c862b01fa31da1fb490cf9f535f2d66b1f9e
 * Function bodies unchanged; linked only with CARTPOLE_MEMORY64=1.
 * memcpy requires nonoverlapping ranges. Word accesses are naturally aligned.
 * Compile with -fno-builtin -fno-tree-loop-distribute-patterns.
 */
#include <stddef.h>
#include <stdint.h>
typedef uint64_t cp_word __attribute__((may_alias));

void *memcpy(void *destination, const void *source, size_t length) {
    unsigned char *d = destination;
    const unsigned char *s = source;
    if ((((uintptr_t)d ^ (uintptr_t)s) & 7u) == 0) {
        while (length && ((uintptr_t)d & 7u)) {
            *d++ = *s++;
            --length;
        }
        while (length >= 8) {
            *(cp_word *)d = *(const cp_word *)s;
            d += 8;
            s += 8;
            length -= 8;
        }
    }
    while (length--) *d++ = *s++;
    return destination;
}

void *memset(void *destination, int value, size_t length) {
    unsigned char *d = destination;
    const unsigned char byte = (unsigned char)value;
    while (length && ((uintptr_t)d & 7u)) {
        *d++ = byte;
        --length;
    }
    const cp_word word = (cp_word)byte * UINT64_C(0x0101010101010101);
    while (length >= 8) {
        *(cp_word *)d = word;
        d += 8;
        length -= 8;
    }
    while (length--) *d++ = byte;
    return destination;
}
