// Colour-snapshot step (docs/render-frontend/behavior/colour-snapshot.md): the source texel at the
// target pixel, unchanged.
@group(1) @binding(0) var source: texture_2d<f32>;
@group(1) @binding(1) var nearest: sampler;

@fragment
fn colour_snapshot(@location(0) at: vec2<f32>) -> @location(0) vec4<f32> {
    return textureSampleLevel(source, nearest, at, 0.0);
}
