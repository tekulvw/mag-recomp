// Depth-colour step, packed Z24S8 encoding (docs/render-frontend/behavior/depth-as-colour.md):
// the A8R8G8B8 lanes of the Z24S8 word with a zero stencil, stored red = z[15:8],
// green = z[7:0], blue = 0, alpha = z[23:16].
@group(1) @binding(0) var source: texture_depth_2d;
@group(1) @binding(1) var nearest: sampler;

// round_half_up(clamp(d, 0, 1) * (2^24 - 1)), exactly, from the float's bits. NaN, negative
// values and negative zero give 0. For d in (0, 1), d = significand * 2^-shift with
// shift >= 24, and the product significand * (2^24 - 1) needs 48 bits: it is kept as a
// (high, low) pair of 32-bit words.
fn z24(bits: u32) -> u32 {
    if ((bits & 0x80000000u) != 0u || bits > 0x7f800000u) {
        return 0u;
    }
    if (bits >= 0x3f800000u) {
        return 0xffffffu;
    }
    let exponent = bits >> 23u;
    var significand = bits & 0x7fffffu;
    var shift = 149u;
    if (exponent != 0u) {
        significand = significand | 0x800000u;
        shift = 150u - exponent;
    }
    // The product is below 2^48, so from shift 49 on the half step alone exceeds it.
    if (shift > 48u) {
        return 0u;
    }
    // significand * 2^24 - significand.
    var high = significand >> 8u;
    var low = significand << 24u;
    if (low < significand) {
        high = high - 1u;
    }
    low = low - significand;
    // Plus half a step, 2^(shift - 1).
    let half = shift - 1u;
    if (half < 32u) {
        let sum = low + (1u << half);
        if (sum < low) {
            high = high + 1u;
        }
        low = sum;
    } else {
        high = high + (1u << (half - 32u));
    }
    if (shift < 32u) {
        return (low >> shift) | (high << (32u - shift));
    }
    return high >> (shift - 32u);
}

@fragment
fn depth_colour_packed(@location(0) at: vec2<f32>) -> @location(0) vec4<f32> {
    let z = z24(bitcast<u32>(textureSampleLevel(source, nearest, at, 0)));
    let bytes = vec4<u32>((z >> 8u) & 0xffu, z & 0xffu, 0u, z >> 16u);
    return vec4<f32>(bytes) / 255.0;
}
