int cpu_supported(void);
void svml_block(const float *source, float *destination);

__declspec(dllexport) int candidate_asinh(
    const float *source, float *destination, unsigned long long count
) {
    if (!cpu_supported())
        return 1;
    if (!source || !destination || !count || count % 16)
        return 2;

    // The verified rare-branch cutoff is FLT_MAX. Refuse all NaNs and
    // infinities before entering the kernel, including signaling NaNs.
    for (unsigned long long index = 0; index < count; ++index) {
        unsigned int bits;
        __builtin_memcpy(&bits, source + index, sizeof(bits));
        if ((bits & 0x7f800000u) == 0x7f800000u)
            return 3;
    }
    for (unsigned long long index = 0; index < count; index += 16)
        svml_block(source + index, destination + index);
    return 0;
}
