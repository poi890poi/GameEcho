// Both hot loops retire 34 architectural instructions per iteration.
// Entry/exit, chunk scheduling, JNI, and allocator instructions are additional.
.text
.p2align 4
.global ge_arithmetic
.type ge_arithmetic,%function
ge_arithmetic:
    mov x9, #17
    mov x10, #31
    cbz x0, 2f
1:
    .rept 16
    add x9, x9, x10
    eor x10, x10, x9
    .endr
    subs x0, x0, #1
    b.ne 1b
2:
    mov x0, x9
    ret
.size ge_arithmetic, .-ge_arithmetic

.p2align 4
.global ge_memory
.type ge_memory,%function
ge_memory:
    // x0 iterations, x1 buffer, x2 byte mask, x3 persistent byte offset.
    mov x10, x3
    cbz x0, 2f
1:
    .rept 8
    ldr x9, [x1, x10]
    str x9, [x1, x10]
    add x10, x10, #64
    and x10, x10, x2
    .endr
    subs x0, x0, #1
    b.ne 1b
2:
    mov x0, x10
    ret
.size ge_memory, .-ge_memory
.section .note.GNU-stack,"",%progbits
