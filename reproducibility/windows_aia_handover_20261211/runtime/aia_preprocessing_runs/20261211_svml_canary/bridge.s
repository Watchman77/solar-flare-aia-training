.text

# Check FMA, AVX, OSXSAVE, the full ZMM state, and the SKX AVX-512 subsets.
.globl cpu_supported
.seh_proc cpu_supported
cpu_supported:
    pushq %rbx
    .seh_pushreg %rbx
    .seh_endprologue
    xorl %eax, %eax
    cpuid
    cmpl $7, %eax
    jb unsupported
    movl $1, %eax
    cpuid
    andl $0x18001000, %ecx
    cmpl $0x18001000, %ecx
    jne unsupported
    xorl %ecx, %ecx
    xgetbv
    andl $0xe6, %eax
    cmpl $0xe6, %eax
    jne unsupported
    movl $7, %eax
    xorl %ecx, %ecx
    cpuid
    andl $0xd0030000, %ebx
    cmpl $0xd0030000, %ebx
    jne unsupported
    movl $1, %eax
    popq %rbx
    ret
unsupported:
    xorl %eax, %eax
    popq %rbx
    ret
.seh_endproc

# Windows receives source/destination pointers in RCX/RDX. The private
# SVML entry takes and returns its 16 lanes in ZMM0.
.globl svml_block
.seh_proc svml_block
svml_block:
    subq $200, %rsp
    .seh_stackalloc 200
    movaps %xmm6, 32(%rsp)
    .seh_savexmm %xmm6, 32
    movaps %xmm7, 48(%rsp)
    .seh_savexmm %xmm7, 48
    movaps %xmm8, 64(%rsp)
    .seh_savexmm %xmm8, 64
    movaps %xmm9, 80(%rsp)
    .seh_savexmm %xmm9, 80
    movaps %xmm10, 96(%rsp)
    .seh_savexmm %xmm10, 96
    movaps %xmm11, 112(%rsp)
    .seh_savexmm %xmm11, 112
    movaps %xmm12, 128(%rsp)
    .seh_savexmm %xmm12, 128
    movaps %xmm13, 144(%rsp)
    .seh_savexmm %xmm13, 144
    movaps %xmm14, 160(%rsp)
    .seh_savexmm %xmm14, 160
    movaps %xmm15, 176(%rsp)
    .seh_savexmm %xmm15, 176
    .seh_endprologue
    movq %rdx, 192(%rsp)
    vmovups (%rcx), %zmm0
    call __svml_asinhf16
    movq 192(%rsp), %rdx
    vmovups %zmm0, (%rdx)
    vzeroupper
    movaps 32(%rsp), %xmm6
    movaps 48(%rsp), %xmm7
    movaps 64(%rsp), %xmm8
    movaps 80(%rsp), %xmm9
    movaps 96(%rsp), %xmm10
    movaps 112(%rsp), %xmm11
    movaps 128(%rsp), %xmm12
    movaps 144(%rsp), %xmm13
    movaps 160(%rsp), %xmm14
    movaps 176(%rsp), %xmm15
    addq $200, %rsp
    ret
.seh_endproc
