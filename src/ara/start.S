# Bare-metal entry for the CVA6 + Ara simulation platform.
.section .text.init
.globl _start
.type _start, @function
_start:
  la sp, __stack_top
.option push
.option norelax
  la gp, __global_pointer$
.option pop

  la t0, __bss_start
  la t1, __bss_end
.Lclear_bss:
  bgeu t0, t1, .Linit
  sb zero, 0(t0)
  addi t0, t0, 1
  j .Lclear_bss
.Linit:
  la t0, trap_entry
  csrw mtvec, t0
#ifdef RSHARC_ARA_ENABLE_VECTOR
  li t0, 0x6200  # FS and VS enabled
#else
  li t0, 0x6000  # FS enabled
#endif
  csrs mstatus, t0
  csrwi fcsr, 0
#ifdef RSHARC_ARA_ENABLE_VECTOR
  csrwi vstart, 0
#endif

  call rsharc_run_constructors
  call main
  tail rsharc_exit

.align 2
trap_entry:
  csrr a0, mcause
  csrr a1, mepc
  tail rsharc_trap
