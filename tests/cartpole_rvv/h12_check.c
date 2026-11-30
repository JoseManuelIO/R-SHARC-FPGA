/* Expose the actual H12 implementation only in the validation binary. */
#include "slsqp.c"

#if defined(RSHARC_CARTPOLE_RVV) && RSHARC_CARTPOLE_RVV
#define TEST_H12 test_h12_vector
#else
#define TEST_H12 test_h12_scalar
#endif

void TEST_H12(int mode, int pivot, int first, int m, double *u, int iue,
              double *up, double *c, int ice, int icv, int ncv)
{
    h12_(&mode, &pivot, &first, &m, u, &iue, up, c, &ice, &icv, &ncv);
}
