// Depth-colour step, normalised-depth encoding (docs/render-frontend/behavior/depth-as-colour.md):
// clamp(d, 0, 1) in red; NaN, negative values and negative zero give 0.
@group(1) @binding(0) var source: texture_depth_2d;
@group(1) @binding(1) var nearest: sampler;

@fragment
fn depth_colour_normalised(@location(0) at: vec2<f32>) -> @location(0) vec4<f32> {
    let d = textureSampleLevel(source, nearest, at, 0);
    let bits = bitcast<u32>(d);
    var value = min(d, 1.0);
    if ((bits & 0x80000000u) != 0u || bits > 0x7f800000u) {
        value = 0.0;
    }
    return vec4<f32>(value, 0.0, 0.0, 1.0);
}
