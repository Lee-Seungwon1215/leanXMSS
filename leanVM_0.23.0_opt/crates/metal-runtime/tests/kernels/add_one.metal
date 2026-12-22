#include <metal_stdlib>
using namespace metal;

kernel void add_one(device const uint *input [[buffer(0)]],
                    device uint *output [[buffer(1)]],
                    uint i [[thread_position_in_grid]]) {
    output[i] = input[i] + 1u;
}
