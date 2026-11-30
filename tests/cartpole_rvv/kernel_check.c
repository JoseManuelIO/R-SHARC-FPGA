/* Adapted from R-SHARC/baremetal/cartpole/rvv/kernel_check.c.
 * Validate ordered DOT, AXPY and optional COLBLOCK through actual H12 dispatch.
 * Preserve finite bit-exact comparison; no timing claims from this test.
 */
#include "kernels.h"
#include <math.h>
#include <stdint.h>
#include <stdio.h>

void test_h12_scalar(int, int, int, int, double *, int, double *, double *, int, int, int);
void test_h12_vector(int, int, int, int, double *, int, double *, double *, int, int, int);

static double x[16000], y[16000], expected[16000], u[16000], uref[16000];
static unsigned checks, exact_checks, h12_cases, colblock_cases;
static double maximum_error;

static int same(double a, double b)
{
    union { double d; uint64_t u; } aa = {a}, bb = {b};
    double error = fabs(a - b);
    ++checks;
    exact_checks += aa.u == bb.u;
    if (error > maximum_error) maximum_error = error;
    return isfinite(a) && isfinite(b) && aa.u == bb.u;
}

static int fail(int code)
{
    printf("RVV_KERNEL_CHECK FAIL code=%d checks=%u exact_checks=%u max_abs=%.17g\n",
           code, checks, exact_checks, maximum_error);
    return code;
}

int main(void)
{
    unsigned long vlenb, fcsr;
    __asm__ volatile("csrr %0, vlenb" : "=r"(vlenb));
    __asm__ volatile("csrr %0, fcsr" : "=r"(fcsr));
    size_t vl = __riscv_vsetvl_e64m1(4);
    vfloat64m1_t probe = __riscv_vfmv_v_f_f64m1(7.0, vl);
    if (vlenb != 32 || vl != 4 || fcsr != 0 ||
        __riscv_vfmv_f_s_f64m1_f64(probe) != 7.0) return fail(10);

    const int lengths[] = {0, 1, 3, 4, 5, 15, 16, 17, 79, 80, 85};
    const int strides[][2] = {{1,1}, {80,85}, {80,170}};
    for (unsigned z = 0; z < sizeof lengths / sizeof *lengths; ++z) {
        int n = lengths[z];
        for (unsigned p = 0; p < sizeof strides / sizeof *strides; ++p) {
            int sx = strides[p][0], sy = strides[p][1];
            for (int i = 0; i < 16000; ++i) {
                x[i] = (double)(i % 31 - 15) / 17.0;
                y[i] = expected[i] = (double)(i % 23 - 11) / 13.0;
            }
            double reference = 0.375;
            for (int i = 0; i < n; ++i) reference += x[i*sx] * y[i*sy];
            if (!same(rsharc_rvv_dot_strided_f64(n,x,sx,y,sy,.375),reference)) return fail(11);
            for (int i = 0; i < n; ++i) expected[i*sy] += .37 * x[i*sx];
            rsharc_rvv_axpy_strided_f64(n,.37,x,sx,y,sy);
            for (int i = 0; i < 16000; ++i) if (!same(y[i],expected[i])) return fail(12);
        }
    }
    const double cancel[] = {1e16,1.0,-1e16,2.0,3.0,-5.0,7.0};
    double sum = .5;
    for (int i=0;i<7;++i) { x[i]=cancel[i]; y[i]=1.0; sum += x[i]*y[i]; }
    if (!same(rsharc_rvv_dot_strided_f64(7,x,1,y,1,.5),sum)) return fail(13);

    const int columns[] = {1,3,4,5,16,17};
    const int tails[] = {0,15,16,17,85};
    for (int mode = 1; mode <= 2; ++mode)
        for (int spacing = 85; spacing <= 170; spacing += 85)
            for (unsigned z=0;z<sizeof tails/sizeof *tails;++z)
                for (unsigned p=0;p<sizeof columns/sizeof *columns;++p) {
                    int ncv=columns[p], m=tails[z]+2, first=3, pivot=1, iue=80;
                    for (int i=0;i<16000;++i) {
                        x[i]=expected[i]=(double)(i%19-9)/29.0;
                        u[i]=uref[i]=(double)(i%17-8)/31.0;
                    }
                    u[pivot*iue+1]=uref[pivot*iue+1]=1.25;
                    for (int i=1;i<=m;++i)
                        x[1+spacing*(i-1)]=expected[1+spacing*(i-1)]=0.0;
                    double up=-2.0, upref=up;
                    test_h12_scalar(mode,pivot,first,m,uref+iue+1,iue,&upref,expected+1,spacing,1,ncv);
                    test_h12_vector(mode,pivot,first,m,u+iue+1,iue,&up,x+1,spacing,1,ncv);
                    ++h12_cases;
#if defined(RSHARC_CARTPOLE_COLBLOCK) && RSHARC_CARTPOLE_COLBLOCK
                    if (mode == 2 && ncv >= 16 && tails[z] >= 16) ++colblock_cases;
#endif
                    if (!same(up,upref)) return fail(14);
                    for (int i=0;i<16000;++i)
                        if (!same(x[i],expected[i]) || !same(u[i],uref[i])) return fail(15);
                }

    /* U and C can share a matrix: distinct columns have no inter-iteration
     * write/read overlap even though their address ranges are interleaved. */
    for (int mode=1;mode<=2;++mode)
        for (unsigned z=1;z<sizeof tails/sizeof *tails;++z) {
            int m=tails[z]+2;
            for (int i=0;i<16000;++i) x[i]=expected[i]=(double)(i%19-9)/29.0;
            x[81]=expected[81]=1.25;
            for (int i=1;i<=m;++i) x[82+80*(i-1)]=expected[82+80*(i-1)]=0.0;
            double up=-2.0, upref=up;
            test_h12_scalar(mode,1,3,m,expected+81,80,&upref,expected+82,80,1,17);
            test_h12_vector(mode,1,3,m,x+81,80,&up,x+82,80,1,17);
            ++h12_cases;
            if (!same(up,upref)) return fail(17);
            for (int i=0;i<16000;++i) if (!same(x[i],expected[i])) return fail(18);
        }
    printf("RVV_KERNEL_CHECK PASS checks=%u exact_checks=%u max_abs=%.17g "
           "h12_cases=%u colblock_cases=%u vlenb=%lu vl=%lu\n",
           checks, exact_checks, maximum_error, h12_cases, colblock_cases, vlenb, (unsigned long)vl);
    return 0;
}
