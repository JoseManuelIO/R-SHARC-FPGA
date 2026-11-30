/* Recovered unchanged from R-SHARC/first_step_pair/test_memory_candidate.c.
 * Original SHA256: 2a4515054b34dd5b788d3d9ad212669b7d5f7bec6f98c796c55e8fad49fac315
 */
/* Test the isolated scalar routines under native ASan and directly in RV64.
 * Candidate symbols are renamed so they do not replace the test runtime libc.
 */
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#ifdef CP_NATIVE_GUARDS
#include <sys/mman.h>
#include <unistd.h>
#endif
void *cp_candidate_memcpy(void *, const void *, size_t);
void *cp_candidate_memset(void *, int, size_t);
static unsigned char source[8300], destination[8300];
static unsigned long tests;
static const int values[] = {0, 1, 127, 128, 255, 256, -1, -256, 0x1234};
static unsigned char pattern(size_t i) { return (unsigned char)(73*i+17); }
static int fail(const char *kind, size_t n, size_t s, size_t d, size_t i) {
    printf("MEMORY_TEST_FAIL %s n=%lu src=%lu dst=%lu index=%lu\n", kind,
           (unsigned long)n, (unsigned long)s, (unsigned long)d, (unsigned long)i);
    return 1;
}
static int regular(size_t n) {
    const size_t span=n+96;
    for(size_t i=0;i<span;++i) source[i]=pattern(i);
    for(size_t s=0;s<16;++s) for(size_t d=0;d<16;++d) {
        for(size_t i=0;i<span;++i) destination[i]=0xa5;
        if(cp_candidate_memcpy(destination+32+d,source+32+s,n)!=destination+32+d)
            return fail("copy_return",n,s,d,0);
        for(size_t i=0;i<span;++i) {
            unsigned char expected=i>=32+d && i<32+d+n ? pattern(i-d+s) : 0xa5;
            if(destination[i]!=expected) return fail("copy_bytes_or_canary",n,s,d,i);
        }
        ++tests;
    }
    for(size_t i=0;i<span;++i) if(source[i]!=pattern(i)) return fail("source_changed",n,0,0,i);
    for(size_t d=0;d<16;++d) for(size_t v=0;v<sizeof(values)/sizeof(values[0]);++v) {
        for(size_t i=0;i<span;++i) destination[i]=0xa5;
        if(cp_candidate_memset(destination+32+d,values[v],n)!=destination+32+d)
            return fail("fill_return",n,v,d,0);
        for(size_t i=0;i<span;++i) {
            unsigned char expected=i>=32+d && i<32+d+n ? (unsigned char)values[v] : 0xa5;
            if(destination[i]!=expected) return fail("fill_bytes_or_canary",n,v,d,i);
        }
        ++tests;
    }
    return 0;
}
#ifdef CP_NATIVE_GUARDS
static int protected_boundaries(void) {
    size_t page=(size_t)sysconf(_SC_PAGESIZE), extent=4*page;
    unsigned char *a=mmap(0,extent,PROT_NONE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
    unsigned char *b=mmap(0,extent,PROT_NONE,MAP_PRIVATE|MAP_ANONYMOUS,-1,0);
    if(a==MAP_FAILED || b==MAP_FAILED) return fail("mmap",0,0,0,0);
    if(mprotect(a+page,2*page,PROT_READ|PROT_WRITE) || mprotect(b+page,2*page,PROT_READ|PROT_WRITE))
        return fail("mprotect",0,0,0,0);
    unsigned char *src=a+page, *dst=b+page;
    for(size_t i=0;i<2*page;++i) src[i]=pattern(i);
    /* End against an inaccessible page: catch overreads as well as overwrites.
     * Vary the other pointer alignment independently in both directions.
     */
    for(size_t n=0;n<=1025;++n) for(size_t off=0;off<16;++off) {
        unsigned char *se=src+2*page-n, *de=dst+2*page-n;
        if(cp_candidate_memcpy(dst+off,se,n)!=dst+off) return 1;
        for(size_t i=0;i<n;++i) if(dst[off+i]!=se[i]) return fail("source_boundary",n,0,off,i);
        ++tests;
        if(cp_candidate_memcpy(de,src+off,n)!=de) return 1;
        for(size_t i=0;i<n;++i) if(de[i]!=src[off+i]) return fail("destination_boundary",n,off,0,i);
        ++tests;
        if(cp_candidate_memset(de,-1,n)!=de) return 1;
        for(size_t i=0;i<n;++i) if(de[i]!=255) return fail("fill_boundary",n,0,off,i);
        ++tests;
    }
    if(munmap(a,extent) || munmap(b,extent)) return 1;
    return 0;
}
#endif
int main(void) {
    for(size_t n=0;n<=257;++n) if(regular(n)) return 1;
    const size_t large[]={511,512,513,1023,1024,1025,4095,4096,4097,8191,8192};
    for(size_t i=0;i<sizeof(large)/sizeof(large[0]);++i) if(regular(large[i])) return 1;
#ifdef CP_NATIVE_GUARDS
    if(protected_boundaries()) return 1;
#endif
    printf("MEMORY_TEST_PASS cases=%lu\n",tests);
    fflush(stdout);
    return 0;
}
