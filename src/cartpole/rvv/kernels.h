#ifndef RSHARC_CARTPOLE_RVV_KERNELS_H
#define RSHARC_CARTPOLE_RVV_KERNELS_H
#include <stddef.h>
#include <riscv_vector.h>
#if defined(RSHARC_ARA_PROFILE) && RSHARC_ARA_PROFILE == 2
#include "cva6_profile.h"
#endif

/* Recovered AXPY, ordered DOT and COLBLOCK kernels, 2026-11-30.
 * Optional Ara precision probes leave the mathematical operations unchanged.
 * Source: R-SHARC/baremetal/cartpole/rvv/kernels.h
 * Source repository HEAD: 846b0798813468f29c9bd70e7eec4b1078e7fea2
 * Source file SHA256:
 * 84245a93782335a808734772e0810221b051df14b78c8548181e4de2532a6290
 * Historical validation: R-SHARC/artifacts/baremetal/cartpole/rvv/
 * RV02/20261019T121654184499Z (finite test outputs bit-exact in Spike).
 * Keep separate multiply/add operations and ordered DOT accumulation.
 * COLBLOCK is optional; its historical dispatch is restricted to matching layouts.
 *
 * Scalar reference at recovery:
 * R-SHARC-FPGA HEAD: 5dc09953ba7fb9d7b4fe1b020c764d19276b6c8e
 * Makefile SHA256:
 * ba49edc070c7ac3b770a0c3eb48f41e6661baf5b64194738def24987d78325de
 * Local compiler: riscv64-unknown-elf-gcc (GCC) 15.2.0
 * Path: R-SHARC/compiles/toolchains/riscv64-unknown-elf-medany/bin/
 *       riscv64-unknown-elf-gcc
 * Compiler SHA256:
 * 1a54ffaaa74f481ca06c3a7e700a4edec16d542b86f10a0ecff913be7b62af33
 * Verified configuration: build/raw-unroll-2, PROFILE=verilator,
 * CARTPOLE_STEPS=2, CARTPOLE_PROFILE_GROUP=A,
 * CARTPOLE_PROFILE_REGIONS=full.
 * Effective NLopt flags (CMakeCache.txt):
 * -march=rv64gc -mabi=lp64d -mcmodel=medany
 * -fno-fast-math -ffp-contract=off -funroll-loops -O2 -DNDEBUG
 * -I<repo>/src/common -DRSHARC_CVA6_PROFILE_ENABLE=1
 * -DRSHARC_CVA6_REGION_MODE=2 -DRSHARC_CVA6_PROFILE_GROUP=1
 */
static void rsharc_rvv_axpy_strided_f64(int n, double alpha, const double *x,
                                      int sx, double *y, int sy)
{
    while (n > 0) {
        size_t vl = __riscv_vsetvl_e64m1((size_t)n);
        vfloat64m1_t vx = __riscv_vlse64_v_f64m1(x, (ptrdiff_t)sx * 8, vl);
        vfloat64m1_t vy = __riscv_vlse64_v_f64m1(y, (ptrdiff_t)sy * 8, vl);
        vfloat64m1_t product = __riscv_vfmul_vf_f64m1(vx, alpha, vl);
        vy = __riscv_vfadd_vv_f64m1(vy, product, vl);
        __riscv_vsse64_v_f64m1(y, (ptrdiff_t)sy * 8, vy, vl);
        x += vl * sx;
        y += vl * sy;
        n -= (int)vl;
    }
}

static double rsharc_rvv_dot_strided_f64(int n, const double *x, int sx,
                                       const double *y, int sy, double sum)
{
    while (n > 0) {
        size_t vl = __riscv_vsetvl_e64m1((size_t)n);
        vfloat64m1_t vx = __riscv_vlse64_v_f64m1(x, (ptrdiff_t)sx * 8, vl);
        vfloat64m1_t vy = __riscv_vlse64_v_f64m1(y, (ptrdiff_t)sy * 8, vl);
        vfloat64m1_t products = __riscv_vfmul_vv_f64m1(vx, vy, vl);
        vfloat64m1_t seed = __riscv_vfmv_v_f_f64m1(sum, 1);
        vfloat64m1_t reduced = __riscv_vfredosum_vs_f64m1_f64m1(products, seed, vl);
        sum = __riscv_vfmv_f_s_f64m1_f64(reduced);
        x += vl * sx;
        y += vl * sy;
        n -= (int)vl;
    }
    return sum;
}

/* Each lane owns a column. No cross-column reduction; preserve row order. */
static void rsharc_rvv_h12_apply_cols_f64(int ncv, int pivot, int first,
                                        int m, int ice, int iue, double up,
                                        double b, const double *u, double *c)
{
    for (int j = 1; j <= ncv;) {
        size_t vl = __riscv_vsetvl_e64m1((size_t)(ncv - j + 1));
#if defined(RSHARC_ARA_PROFILE) && RSHARC_ARA_PROFILE == 2
        const cp_region_sample accum_begin = cp_rvv_region_read();
#endif
        int at = j + ice * (pivot - 1);
        vfloat64m1_t cp = __riscv_vle64_v_f64m1(c + at, vl);
        vfloat64m1_t sum = __riscv_vfmul_vf_f64m1(cp, up, vl);
        for (int i = first; i <= m; ++i) {
            vfloat64m1_t row = __riscv_vle64_v_f64m1(c + j + ice * (i - 1), vl);
            vfloat64m1_t product = __riscv_vfmul_vf_f64m1(row, u[i * iue + 1], vl);
            sum = __riscv_vfadd_vv_f64m1(sum, product, vl);
        }
#if defined(RSHARC_ARA_PROFILE) && RSHARC_ARA_PROFILE == 2
        /* Compiler dependency: both vector values must precede the boundary.
         * No calls/stores to totals while these vectors are live. */
        __asm__ volatile("" : "+vr"(sum), "+vr"(cp) :: "memory");
        const cp_region_sample update_begin = cp_rvv_region_read();
#endif
        /* Scalar H12 skips columns whose unscaled sum is zero. */
        vbool64_t active = __riscv_vmfne_vf_f64m1_b64(sum, 0.0, vl);
        sum = __riscv_vfmul_vf_f64m1(sum, b, vl);
        vfloat64m1_t product = __riscv_vfmul_vf_f64m1(sum, up, vl);
        cp = __riscv_vfadd_vv_f64m1(cp, product, vl);
        __riscv_vse64_v_f64m1_m(active, c + at, cp, vl);
        for (int i = first; i <= m; ++i) {
            double *at_row = c + j + ice * (i - 1);
            vfloat64m1_t row = __riscv_vle64_v_f64m1(at_row, vl);
            product = __riscv_vfmul_vf_f64m1(sum, u[i * iue + 1], vl);
            row = __riscv_vfadd_vv_f64m1(row, product, vl);
            __riscv_vse64_v_f64m1_m(active, at_row, row, vl);
        }
#if defined(RSHARC_ARA_PROFILE) && RSHARC_ARA_PROFILE == 2
        const cp_region_sample update_end = cp_rvv_region_read();
        cp_accumulate(CP_COLBLOCK_ACCUM, cp_region_delta(accum_begin, update_begin));
        cp_accumulate(CP_COLBLOCK_UPDATE, cp_region_delta(update_begin, update_end));
#endif
        j += (int)vl;
    }
}

#endif
